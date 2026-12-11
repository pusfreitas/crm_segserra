import io
import unicodedata
import pandas as pd
import streamlit as st
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from database import conectar_db, obter_servicos_cadastrados, ERROS_INTEGRIDADE
from utils import formatar_moeda


def _normalizar_cabecalho(texto):
    s = unicodedata.normalize("NFKD", str(texto or "").strip().lower())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def _converter_valor_planilha(val):
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return 0.0
    if isinstance(val, (int, float)):
        return max(0.0, float(val))
    s = str(val).strip()
    if not s:
        return 0.0
    s = s.replace("R$", "").replace("r$", "").replace(" ", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return max(0.0, float(s))
    except Exception:
        return 0.0


def _converter_situacao_planilha(val):
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return True
    if isinstance(val, bool):
        return val
    s = _normalizar_cabecalho(val)
    if any(tok in s for tok in ("inativ", "nao", "false", "desativ")) or s == "0":
        return False
    return True


def gerar_planilha_modelo_servicos_bytes(servicos_atuais=None):
    """Gera planilha .xlsx modelo com as 4 colunas: Serviço, Valor, Situação e Descrição."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Serviços"

    cabecalhos = ["Serviço", "Valor", "Situação", "Descrição"]
    ws.append(cabecalhos)

    fill_hdr = PatternFill(start_color="0F2F34", end_color="0F2F34", fill_type="solid")
    font_hdr = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for col_idx in range(1, 5):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = fill_hdr
        cell.font = font_hdr
        cell.alignment = Alignment(horizontal="left" if col_idx != 2 else "right", vertical="center")
    ws.row_dimensions[1].height = 24

    linhas = servicos_atuais or [
        {
            "nome": "Exemplo: PGR + PCMSO Anual",
            "valor_padrao": 1200.00,
            "ativo": True,
            "descricao": "Elaboração e gestão anual de PGR e PCMSO conforme NRs vigentes.",
        }
    ]
    for idx_r, s in enumerate(linhas, start=2):
        ws.cell(row=idx_r, column=1, value=str(s.get("nome") or "")[:140])
        c_val = ws.cell(row=idx_r, column=2, value=float(s.get("valor_padrao") or 0.0))
        c_val.number_format = "#,##0.00"
        ws.cell(row=idx_r, column=3, value="Ativo" if s.get("ativo", True) else "Inativo")
        ws.cell(row=idx_r, column=4, value=str(s.get("descricao") or "")[:500])

    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 60

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def ler_planilha_servicos_bytes(conteudo_bytes, nome_arquivo=""):
    """Lê arquivos .xlsx ou .xls e retorna (registros_validos, erro_msg)."""
    ext = str(nome_arquivo or "").lower().rsplit(".", 1)[-1] if "." in str(nome_arquivo or "") else ""
    engine = "xlrd" if ext == "xls" else "openpyxl"
    try:
        df_raw = pd.read_excel(io.BytesIO(conteudo_bytes), engine=engine)
    except Exception as exc:
        return None, f"Não foi possível ler a planilha ({exc}). Verifique se o arquivo é um .xls ou .xlsx válido."

    if df_raw.empty:
        return None, "A planilha está vazia."

    mapa_colunas = {}
    for col in df_raw.columns:
        norm = _normalizar_cabecalho(col)
        if norm in ("servico", "nome", "nome do servico", "servicos"):
            mapa_colunas["servico"] = col
        elif norm in ("valor", "valor padrao", "valor referencia", "valor de referencia", "preco"):
            mapa_colunas["valor"] = col
        elif norm in ("situacao", "status", "ativo"):
            mapa_colunas["situacao"] = col
        elif norm in ("descricao", "escopo", "descricao / escopo padrao", "observacoes"):
            mapa_colunas["descricao"] = col

    faltando = [lbl for k, lbl in [("servico", "Serviço"), ("valor", "Valor"), ("situacao", "Situação"), ("descricao", "Descrição")] if k not in mapa_colunas]
    if faltando:
        return (
            None,
            "Colunas obrigatórias ausentes na planilha: "
            + ", ".join(faltando)
            + ". Baixe a planilha modelo para usar o formato padrão (Serviço, Valor, Situação, Descrição).",
        )

    registros = []
    vistos = {}
    for _, row in df_raw.iterrows():
        raw_nome = row[mapa_colunas["servico"]]
        if raw_nome is None or (isinstance(raw_nome, float) and pd.isna(raw_nome)):
            continue
        nome = str(raw_nome).strip()[:140]
        if not nome:
            continue
        valor = _converter_valor_planilha(row[mapa_colunas["valor"]])
        ativo = _converter_situacao_planilha(row[mapa_colunas["situacao"]])
        raw_desc = row[mapa_colunas["descricao"]]
        desc = "" if (raw_desc is None or (isinstance(raw_desc, float) and pd.isna(raw_desc))) else str(raw_desc).strip()[:500]

        chave_norm = nome.lower()
        item = {"nome": nome, "valor_padrao": round(valor, 2), "ativo": ativo, "descricao": desc}
        if chave_norm in vistos:
            registros[vistos[chave_norm]] = item
        else:
            vistos[chave_norm] = len(registros)
            registros.append(item)

    if not registros:
        return None, "Nenhum serviço válido encontrado na planilha (verifique a coluna 'Serviço')."

    return registros, None


def importar_servicos_em_massa(registros):
    """Inclui novos serviços e atualiza serviços existentes pelo nome (ID gerenciado pelo sistema)."""
    conn = conectar_db()
    cur = conn.cursor()
    existentes = {
        str(r[1] or "").strip().lower(): int(r[0])
        for r in cur.execute("SELECT id, nome FROM servicos").fetchall()
    }
    incluidos = 0
    atualizados = 0
    for item in registros:
        chave = item["nome"].strip().lower()
        if chave in existentes:
            cur.execute(
                """
                UPDATE servicos
                SET nome = ?, descricao = ?, valor_padrao = ?, ativo = ?
                WHERE id = ?
                """,
                (
                    item["nome"][:140],
                    item["descricao"][:500],
                    float(item["valor_padrao"]),
                    1 if item["ativo"] else 0,
                    existentes[chave],
                ),
            )
            atualizados += 1
        else:
            cur.execute(
                """
                INSERT INTO servicos (nome, descricao, valor_padrao, ativo)
                VALUES (?, ?, ?, ?)
                """,
                (
                    item["nome"][:140],
                    item["descricao"][:500],
                    float(item["valor_padrao"]),
                    1 if item["ativo"] else 0,
                ),
            )
            existentes[chave] = int(cur.lastrowid)
            incluidos += 1
    conn.commit()
    conn.close()
    return incluidos, atualizados


def _label_com_limite(titulo, limite):
    return f"{titulo} (máx. {limite} caracteres)"


def _renderizar_tela_edicao_servico(serv_atual, pode_excluir=False):
    """Exibe a tela completa de edição/exclusão do serviço selecionado."""
    sid_atual = int(serv_atual["id"])

    col_voltar, col_titulo = st.columns([1.2, 3.8])
    with col_voltar:
        if st.button("⬅️ Voltar para Listagem", use_container_width=True, key=f"btn_voltar_lista_serv_{sid_atual}"):
            st.session_state["serv_editar_id_ativo"] = None
            st.rerun()
    with col_titulo:
        st.subheader(f"✏️ Editar / Excluir Serviço — #{sid_atual} {serv_atual.get('nome') or ''}")

    st.caption("Altere as informações do serviço abaixo e salve, ou remova o registro do catálogo.")

    with st.form(f"form_editar_servico_{sid_atual}"):
        e1, e2 = st.columns([2.2, 1.0])
        with e1:
            ed_nome = st.text_input(
                _label_com_limite("Nome do Serviço *", 140),
                value=str(serv_atual.get("nome") or "")[:140],
                max_chars=140,
            )
        with e2:
            ed_valor = st.number_input(
                "Valor Padrão de Referência (R$)",
                min_value=0.0,
                value=float(serv_atual.get("valor_padrao") or 0.0),
                step=50.0,
                format="%.2f",
            )

        ed_desc = st.text_area(
            _label_com_limite("Descrição / Escopo Padrão", 500),
            value=str(serv_atual.get("descricao") or "")[:500],
            max_chars=500,
            height=90,
        )
        ed_ativo = st.checkbox("Serviço ativo", value=bool(serv_atual.get("ativo", True)))

        b1, b2 = st.columns([2, 1])
        with b1:
            salvar_ed = st.form_submit_button("💾 Salvar Alterações", type="primary", use_container_width=True)
        with b2:
            excluir_ed = st.form_submit_button("🗑️ Excluir Serviço", use_container_width=True) if pode_excluir else False

        if salvar_ed:
            if not ed_nome.strip():
                st.error("O nome do serviço é obrigatório.")
            else:
                try:
                    conn = conectar_db()
                    conn.execute(
                        """
                        UPDATE servicos
                        SET nome = ?, descricao = ?, valor_padrao = ?, ativo = ?
                        WHERE id = ?
                        """,
                        (
                            ed_nome.strip()[:140],
                            ed_desc.strip()[:500],
                            float(ed_valor or 0.0),
                            1 if ed_ativo else 0,
                            sid_atual,
                        ),
                    )
                    conn.commit()
                    conn.close()
                    st.session_state["serv_editar_id_ativo"] = None
                    st.session_state.msg_sucesso_servico = f"✅ Serviço '{ed_nome.strip()}' atualizado!"
                    st.rerun()
                except ERROS_INTEGRIDADE:
                    st.error("Já existe outro serviço com esse nome.")

        if excluir_ed and pode_excluir:
            conn = conectar_db()
            conn.execute("DELETE FROM servicos WHERE id = ?", (sid_atual,))
            conn.commit()
            conn.close()
            st.session_state["serv_editar_id_ativo"] = None
            st.session_state.msg_sucesso_servico = "🗑️ Serviço removido do catálogo!"
            st.rerun()


def renderizar_tela_servicos(pode_editar=True, pode_excluir=False):
    st.title("🛠️ Catálogo de Serviços")
    st.caption("Cadastre, consulte e edite os serviços disponíveis para seleção em Clientes e Propostas.")

    obter_servicos_cadastrados(apenas_ativos=False)

    if "msg_sucesso_servico" in st.session_state:
        st.success(st.session_state.msg_sucesso_servico)
        st.toast(st.session_state.msg_sucesso_servico)
        del st.session_state.msg_sucesso_servico

    # Se um serviço foi selecionado na listagem e o usuário pode editar, abre a tela de edição/exclusão
    id_serv_ativo = st.session_state.get("serv_editar_id_ativo")
    if id_serv_ativo is not None and pode_editar:
        servicos_all = obter_servicos_cadastrados(apenas_ativos=False)
        serv_encontrado = next((s for s in servicos_all if int(s["id"]) == int(id_serv_ativo)), None)
        if serv_encontrado:
            _renderizar_tela_edicao_servico(serv_encontrado, pode_excluir=pode_excluir)
            return
        else:
            st.session_state["serv_editar_id_ativo"] = None

    if pode_editar:
        with st.expander("➕ Cadastrar Novo Serviço", expanded=False):
            with st.form("form_cadastro_servico", clear_on_submit=True):
                s1, s2 = st.columns([2.2, 1.0])
                with s1:
                    nome_serv = st.text_input(
                        _label_com_limite("Nome do Serviço *", 140),
                        max_chars=140,
                        placeholder="Ex.: LTCAT / Laudo Insalubridade e Periculosidade",
                    )
                with s2:
                    valor_padrao = st.number_input(
                        "Valor Padrão de Referência (R$)",
                        min_value=0.0,
                        step=50.0,
                        format="%.2f",
                    )

                desc_serv = st.text_area(
                    _label_com_limite("Descrição / Escopo Padrão", 500),
                    max_chars=500,
                    height=80,
                    placeholder="Detalhes técnicos, normas aplicáveis ou observações do serviço...",
                )
                ativo_serv = st.checkbox("Serviço ativo para seleção", value=True)

                if st.form_submit_button("💾 Salvar Serviço", type="primary", width="stretch"):
                    if not nome_serv.strip():
                        st.error("Informe o nome do serviço.")
                    else:
                        try:
                            conn = conectar_db()
                            conn.execute(
                                """
                                INSERT INTO servicos (nome, descricao, valor_padrao, ativo)
                                VALUES (?, ?, ?, ?)
                                """,
                                (
                                    nome_serv.strip()[:140],
                                    desc_serv.strip()[:500],
                                    float(valor_padrao or 0.0),
                                    1 if ativo_serv else 0,
                                ),
                            )
                            conn.commit()
                            conn.close()
                            st.session_state.msg_sucesso_servico = f"✅ Serviço '{nome_serv.strip()}' cadastrado!"
                            st.rerun()
                        except ERROS_INTEGRIDADE:
                            st.error("Já existe um serviço cadastrado com esse nome.")

        with st.expander("📊 Importar / Atualizar Serviços via Excel (.xls / .xlsx)", expanded=False):
            st.caption(
                "Baixe a planilha modelo com as 4 colunas (**Serviço**, **Valor**, **Situação**, **Descrição**). "
                "Ao importar, serviços com o mesmo nome são atualizados e novos serviços são incluídos automaticamente (o ID é gerenciado pelo sistema)."
            )
            servicos_para_modelo = obter_servicos_cadastrados(apenas_ativos=False)
            modelo_bytes = gerar_planilha_modelo_servicos_bytes(servicos_para_modelo)

            st.download_button(
                "📥 Baixar Planilha Modelo (.xlsx)",
                data=modelo_bytes,
                file_name="modelo_catalogo_servicos_segserra.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="btn_baixar_modelo_servicos",
            )

            st.session_state.setdefault("serv_upload_nonce", 0)
            arq_excel = st.file_uploader(
                "Selecione a planilha para importar (.xlsx ou .xls)",
                type=["xlsx", "xls"],
                key=f"upload_servicos_excel_{st.session_state['serv_upload_nonce']}",
            )
            if arq_excel is not None:
                registros_imp, erro_imp = ler_planilha_servicos_bytes(arq_excel.getvalue(), arq_excel.name)
                if erro_imp:
                    st.error(erro_imp)
                else:
                    nomes_existentes = {s["nome"].strip().lower() for s in servicos_para_modelo}
                    qtd_novos = sum(1 for r in registros_imp if r["nome"].strip().lower() not in nomes_existentes)
                    qtd_atualizar = len(registros_imp) - qtd_novos
                    st.info(
                        f"**Prévia da importação:** {len(registros_imp)} registro(s) válido(s) — "
                        f"**{qtd_novos}** novo(s) serviço(s) e **{qtd_atualizar}** atualização(ões)."
                    )
                    df_prev_imp = pd.DataFrame(
                        [
                            {
                                "Serviço": r["nome"],
                                "Valor": formatar_moeda(r["valor_padrao"]),
                                "Situação": "🟢 Ativo" if r["ativo"] else "⚪ Inativo",
                                "Descrição": r["descricao"],
                                "Ação": "Atualizar" if r["nome"].strip().lower() in nomes_existentes else "Incluir",
                            }
                            for r in registros_imp
                        ]
                    )
                    st.dataframe(
                        df_prev_imp,
                        width="stretch",
                        hide_index=True,
                        alt="Pré-visualização dos serviços da planilha para importação",
                    )
                    if st.button(
                        "✅ Confirmar Importação de Serviços",
                        type="primary",
                        width="stretch",
                        key="btn_confirmar_import_servicos",
                    ):
                        inc, atu = importar_servicos_em_massa(registros_imp)
                        st.session_state["serv_upload_nonce"] += 1
                        st.session_state.msg_sucesso_servico = (
                            f"✅ Importação concluída: {inc} serviço(s) incluído(s) e {atu} atualizado(s)!"
                        )
                        st.rerun()

    st.divider()
    st.subheader("📋 Serviços Cadastrados")
    if pode_editar:
        st.caption("Clique na caixa de seleção à esquerda de um serviço na listagem para abrir a tela de edição/exclusão.")

    c_busca, c_status = st.columns([2.5, 1.2])
    with c_busca:
        termo_busca = st.text_input(
            _label_com_limite("Buscar serviço por nome ou descrição", 120),
            max_chars=120,
            key="busca_catalogo_servicos",
        )
    with c_status:
        filtro_situacao = st.selectbox(
            "Situação",
            ["Ativos", "Todos", "Inativos"],
            index=0,
            key="filtro_situacao_servicos",
        )

    servicos = obter_servicos_cadastrados(apenas_ativos=False)
    df_serv = pd.DataFrame(servicos)

    if df_serv.empty:
        st.info("Nenhum serviço cadastrado.")
        return

    if termo_busca and termo_busca.strip():
        t = termo_busca.strip().lower()
        df_serv = df_serv[
            df_serv["nome"].fillna("").str.lower().str.contains(t, regex=False)
            | df_serv["descricao"].fillna("").str.lower().str.contains(t, regex=False)
        ]

    if filtro_situacao == "Ativos":
        df_serv = df_serv[df_serv["ativo"] == True]
    elif filtro_situacao == "Inativos":
        df_serv = df_serv[df_serv["ativo"] == False]

    if df_serv.empty:
        st.warning("Nenhum serviço encontrado com os filtros aplicados.")
        return

    df_view = df_serv.copy()
    df_view["Valor Referência"] = df_view["valor_padrao"].apply(formatar_moeda)
    df_view["Situação"] = df_view["ativo"].apply(lambda x: "🟢 Ativo" if x else "⚪ Inativo")

    df_tabela_pronta = df_view[["id", "nome", "Valor Referência", "Situação", "descricao"]].rename(
        columns={
            "id": "ID",
            "nome": "Serviço",
            "descricao": "Descrição",
        }
    )

    try:
        evento = st.dataframe(
            df_tabela_pronta,
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="tabela_servicos_selecao",
        )
        linhas_sel = getattr(getattr(evento, "selection", None), "rows", []) or []
        if linhas_sel and pode_editar:
            idx_linha = linhas_sel[0]
            if 0 <= idx_linha < len(df_serv):
                sid_escolhido = int(df_serv.iloc[idx_linha]["id"])
                st.session_state["serv_editar_id_ativo"] = sid_escolhido
                st.rerun()
    except TypeError:
        st.dataframe(df_tabela_pronta, use_container_width=True, hide_index=True)
        if pode_editar:
            mapa_fallback = {
                f"#{int(r['id'])} — {r['nome']}": int(r["id"])
                for _, r in df_serv.iterrows()
            }
            opcoes_fb = ["— Selecione um serviço para abrir a edição —"] + list(mapa_fallback.keys())
            escolha_fb = st.selectbox("Abrir cadastro do serviço", opcoes_fb, key="serv_editar_fallback_box")
            if escolha_fb != opcoes_fb[0]:
                st.session_state["serv_editar_id_ativo"] = mapa_fallback[escolha_fb]
                st.rerun()
