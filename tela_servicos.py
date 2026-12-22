import io
import json
import unicodedata
import pandas as pd
import streamlit as st
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from database import (
    conectar_db,
    obter_categorias_servico,
    obter_servicos_cadastrados,
    ERROS_INTEGRIDADE,
)
from utils import formatar_moeda


def _normalizar_cabecalho(texto):
    s = unicodedata.normalize("NFKD", str(texto or "").strip().lower())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def _normalizar_chave_descricao(texto):
    """Normaliza a descrição principal do serviço para bloqueio de duplicidade (sem diferenciar caixa/espaços extras)."""
    return " ".join(str(texto or "").strip().lower().split())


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
    """Gera planilha .xlsx modelo EM BRANCO contendo apenas os cabeçalhos das colunas."""
    _ = servicos_atuais  # mantido por compatibilidade de assinatura; modelo é sempre em branco
    wb = Workbook()
    ws = wb.active
    ws.title = "Serviços"

    cabecalhos = ["Descrição", "Valor", "Situação", "Complemento"]
    ws.append(cabecalhos)

    fill_hdr = PatternFill(start_color="0F2F34", end_color="0F2F34", fill_type="solid")
    font_hdr = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for col_idx in range(1, 5):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = fill_hdr
        cell.font = font_hdr
        cell.alignment = Alignment(horizontal="left" if col_idx != 2 else "right", vertical="center")
    ws.row_dimensions[1].height = 24

    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 60

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def ler_planilha_servicos_bytes(conteudo_bytes, nome_arquivo=""):
    """Lê arquivos .xlsx ou .xls e retorna (registros_validos, duplicados_planilha, erro_msg)."""
    ext = str(nome_arquivo or "").lower().rsplit(".", 1)[-1] if "." in str(nome_arquivo or "") else ""
    engine = "xlrd" if ext == "xls" else "openpyxl"
    try:
        df_raw = pd.read_excel(io.BytesIO(conteudo_bytes), engine=engine)
    except Exception as exc:
        return None, [], f"Não foi possível ler a planilha ({exc}). Verifique se o arquivo é um .xls ou .xlsx válido."

    if df_raw.empty:
        return None, [], "A planilha está vazia."

    cols_norm = {col: _normalizar_cabecalho(col) for col in df_raw.columns}
    norm_para_col = {v: k for k, v in cols_norm.items()}

    # Suporta tanto o novo padrão (Descrição, Valor, Situação, Complemento) quanto o antigo (Serviço, Valor, Situação, Descrição)
    col_nome = None
    col_comp = None
    col_valor = None
    col_sit = None

    tem_col_servico = any(v in ("servico", "nome", "nome do servico", "servicos") for v in cols_norm.values())
    tem_col_complemento = any(v in ("complemento", "escopo", "observacoes", "detalhes") for v in cols_norm.values())

    for col, norm in cols_norm.items():
        if norm in ("valor", "valor padrao", "valor referencia", "valor de referencia", "preco"):
            col_valor = col
        elif norm in ("situacao", "status", "ativo"):
            col_sit = col

    if tem_col_servico and not tem_col_complemento:
        # Formato legado: Serviço -> nome | Descrição -> complemento
        for k in ("servico", "nome", "nome do servico", "servicos"):
            if k in norm_para_col:
                col_nome = norm_para_col[k]
                break
        for k in ("descricao", "descricao / escopo padrao", "escopo", "observacoes"):
            if k in norm_para_col:
                col_comp = norm_para_col[k]
                break
    else:
        # Formato padrão atual: Descrição -> nome | Complemento -> complemento
        for k in ("descricao", "servico", "nome", "nome do servico", "servicos"):
            if k in norm_para_col:
                col_nome = norm_para_col[k]
                break
        for k in ("complemento", "escopo", "descricao / escopo padrao", "observacoes", "detalhes"):
            if k in norm_para_col and norm_para_col[k] != col_nome:
                col_comp = norm_para_col[k]
                break

    faltando = []
    if col_nome is None:
        faltando.append("Descrição")
    if col_valor is None:
        faltando.append("Valor")
    if col_sit is None:
        faltando.append("Situação")

    if faltando:
        return (
            None,
            [],
            "Colunas obrigatórias ausentes na planilha: "
            + ", ".join(faltando)
            + ". Baixe a planilha modelo para usar o formato padrão (Descrição, Valor, Situação, Complemento).",
        )

    registros = []
    vistos = set()
    duplicados_planilha = []

    for idx_linha, row in df_raw.iterrows():
        raw_nome = row[col_nome]
        if raw_nome is None or (isinstance(raw_nome, float) and pd.isna(raw_nome)):
            continue
        nome = str(raw_nome).strip()[:140]
        if not nome:
            continue
        valor = _converter_valor_planilha(row[col_valor])
        ativo = _converter_situacao_planilha(row[col_sit])
        if col_comp is not None:
            raw_comp = row[col_comp]
            comp = "" if (raw_comp is None or (isinstance(raw_comp, float) and pd.isna(raw_comp))) else str(raw_comp).strip()[:500]
        else:
            comp = ""

        chave_norm = _normalizar_chave_descricao(nome)
        if chave_norm in vistos:
            duplicados_planilha.append(f"Linha {idx_linha + 2}: {nome}")
            continue
        vistos.add(chave_norm)
        registros.append({"nome": nome, "valor_padrao": round(valor, 2), "ativo": ativo, "descricao": comp})

    if not registros:
        return None, duplicados_planilha, "Nenhum serviço válido encontrado na planilha (verifique a coluna 'Descrição')."

    return registros, duplicados_planilha, None


def existe_servico_com_descricao(descricao_nome, ignorar_id=None):
    """Retorna True se já existir serviço cadastrado com a mesma Descrição (insensível a maiúsculas/espaços)."""
    alvo = _normalizar_chave_descricao(descricao_nome)
    if not alvo:
        return False
    conn = conectar_db()
    rows = conn.execute("SELECT id, nome FROM servicos").fetchall()
    conn.close()
    for sid, nome in rows:
        if ignorar_id is not None and int(sid) == int(ignorar_id):
            continue
        if _normalizar_chave_descricao(nome) == alvo:
            return True
    return False


def verificar_uso_servico(nome_servico):
    """Verifica se um serviço já foi utilizado em Clientes ou Propostas. Retorna (em_uso, motivos)."""
    alvo = _normalizar_chave_descricao(nome_servico)
    if not alvo:
        return False, []

    conn = conectar_db()
    motivos = []

    # 1. Verifica uso em Clientes (servico_interesse)
    cli_rows = conn.execute("SELECT servico_interesse FROM clientes").fetchall()
    qtd_cli = sum(1 for (s_int,) in cli_rows if _normalizar_chave_descricao(s_int) == alvo)
    if qtd_cli > 0:
        motivos.append(f"{qtd_cli} cliente(s) com este serviço de interesse")

    # 2. Verifica uso em Propostas (itens_json e texto servicos legado)
    prop_rows = conn.execute("SELECT itens_json, servicos FROM propostas").fetchall()
    qtd_prop = 0
    for itens_raw, servs_txt in prop_rows:
        usado_nesta = False
        if itens_raw:
            try:
                itens = json.loads(itens_raw)
                if isinstance(itens, list):
                    for it in itens:
                        if isinstance(it, dict) and _normalizar_chave_descricao(it.get("servico")) == alvo:
                            usado_nesta = True
                            break
            except Exception:
                pass
        if not usado_nesta and servs_txt:
            partes = [p.strip() for p in str(servs_txt).replace("\n", ",").split(",") if p.strip()]
            for parte in partes:
                base_p = parte.split(" (", 1)[0].strip()
                if _normalizar_chave_descricao(parte) == alvo or _normalizar_chave_descricao(base_p) == alvo:
                    usado_nesta = True
                    break
        if usado_nesta:
            qtd_prop += 1

    conn.close()

    if qtd_prop > 0:
        motivos.append(f"{qtd_prop} proposta(s) emitida(s)")

    return bool(motivos), motivos


def importar_servicos_em_massa(registros, callback_progresso=None):
    """Inclui somente serviços novos (bloqueia descrições já existentes no catálogo)."""
    conn = conectar_db()
    cur = conn.cursor()
    existentes = {
        _normalizar_chave_descricao(r[1]): int(r[0])
        for r in cur.execute("SELECT id, nome FROM servicos").fetchall()
    }
    incluidos = 0
    bloqueados = []
    total = max(1, len(registros))

    for idx, item in enumerate(registros, start=1):
        chave = _normalizar_chave_descricao(item["nome"])
        if chave in existentes:
            bloqueados.append(item["nome"])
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
            existentes[chave] = int(cur.lastrowid) if cur.lastrowid is not None else -1
            incluidos += 1
        if callback_progresso is not None:
            callback_progresso(idx, total, item["nome"])

    conn.commit()
    conn.close()
    return incluidos, bloqueados


def _label_com_limite(titulo, limite):
    return f"{titulo} (máx. {limite} caracteres)"


def existe_categoria_servico_com_descricao(descricao, ignorar_id=None):
    """Retorna True se já existir categoria de serviço com a mesma Descrição."""
    alvo = _normalizar_chave_descricao(descricao)
    if not alvo:
        return False
    conn = conectar_db()
    rows = conn.execute("SELECT id, descricao FROM categorias_servico").fetchall()
    conn.close()
    for cid, desc in rows:
        if ignorar_id is not None and int(cid) == int(ignorar_id):
            continue
        if _normalizar_chave_descricao(desc) == alvo:
            return True
    return False


def contar_servicos_na_categoria(categoria_id):
    if categoria_id is None:
        return 0
    conn = conectar_db()
    row = conn.execute(
        "SELECT COUNT(*) FROM servicos WHERE categoria_id = ?",
        (int(categoria_id),),
    ).fetchone()
    conn.close()
    return int(row[0] or 0) if row else 0


def _fechar_modal_exclusao_categoria():
    st.session_state.pop("cat_serv_modal_excluir", None)


@st.dialog("🗑️ Confirmar exclusão da categoria", on_dismiss=_fechar_modal_exclusao_categoria)
def _modal_confirmar_exclusao_categoria():
    info = st.session_state.get("cat_serv_modal_excluir")
    if not info:
        st.rerun()
        return

    cid = int(info["id"])
    desc = str(info.get("descricao") or "Categoria")
    st.warning(
        f"⚠️ Tem certeza que deseja excluir definitivamente a categoria **#{cid} — {desc}**?\n\n"
        "Esta ação não pode ser desfeita."
    )
    c1, c2 = st.columns([1.4, 1.0])
    with c1:
        if st.button(
            "🗑️ Sim, excluir definitivamente",
            type="primary",
            width="stretch",
            key=f"btn_modal_conf_del_cat_{cid}",
        ):
            qtd_vinc = contar_servicos_na_categoria(cid)
            if qtd_vinc > 0:
                _fechar_modal_exclusao_categoria()
                st.session_state["erro_categoria_servico"] = (
                    f"🚫 Não é possível excluir '{desc}' pois existem {qtd_vinc} serviço(s) vinculado(s) a ela."
                )
                st.rerun()
            else:
                conn = conectar_db()
                conn.execute("DELETE FROM categorias_servico WHERE id = ?", (cid,))
                conn.commit()
                conn.close()
                _fechar_modal_exclusao_categoria()
                st.session_state.msg_sucesso_servico = f"🗑️ Categoria '{desc}' excluída com sucesso!"
                st.rerun()
    with c2:
        if st.button("Cancelar", width="stretch", key=f"btn_modal_canc_del_cat_{cid}"):
            _fechar_modal_exclusao_categoria()
            st.rerun()


def _renderizar_gestao_categorias_servico(categorias_lista, servicos_lista, pode_excluir=False):
    """Cadastro, edição e exclusão de Categorias de Serviços (campo Descrição)."""
    if "erro_categoria_servico" in st.session_state:
        st.error(st.session_state.pop("erro_categoria_servico"))

    st.caption("Cadastre categorias para organizar os serviços do catálogo e facilitar filtros e relatórios futuros.")

    with st.form("form_nova_categoria_servico", clear_on_submit=True):
        cc1, cc2 = st.columns([3.0, 1.2], vertical_alignment="bottom")
        with cc1:
            nova_cat_desc = st.text_input(
                _label_com_limite("Descrição da Categoria *", 100),
                max_chars=100,
                placeholder="Ex.: Laudos SST, Treinamentos NRs, Medicina Ocupacional...",
            )
        with cc2:
            btn_add_cat = st.form_submit_button("💾 Cadastrar Categoria", type="primary", width="stretch")

        if btn_add_cat:
            if not nova_cat_desc.strip():
                st.error("Informe a Descrição da categoria.")
            elif existe_categoria_servico_com_descricao(nova_cat_desc):
                st.error("Já existe uma categoria cadastrada com esta mesma Descrição.")
            else:
                try:
                    conn = conectar_db()
                    conn.execute(
                        "INSERT INTO categorias_servico (descricao) VALUES (?)",
                        (nova_cat_desc.strip()[:100],),
                    )
                    conn.commit()
                    conn.close()
                    st.session_state.msg_sucesso_servico = (
                        f"✅ Categoria '{nova_cat_desc.strip()}' cadastrada com sucesso!"
                    )
                    st.rerun()
                except ERROS_INTEGRIDADE:
                    st.error("Já existe uma categoria cadastrada com esta mesma Descrição.")

    if not categorias_lista:
        st.info("Nenhuma categoria de serviço cadastrada até o momento.")
        return

    contagem_por_cat = {}
    for srv in servicos_lista:
        cid_s = srv.get("categoria_id")
        if cid_s is not None:
            contagem_por_cat[int(cid_s)] = contagem_por_cat.get(int(cid_s), 0) + 1

    st.markdown("**Editar ou Excluir Categoria Existente**")
    mapa_cats = {int(c["id"]): c for c in categorias_lista}
    ids_cats = list(mapa_cats.keys())
    cid_sel = int(
        st.selectbox(
            "Selecione a categoria",
            ids_cats,
            format_func=lambda cid: f"{mapa_cats[cid]['descricao']} ({contagem_por_cat.get(cid, 0)} serviço(s))",
            key="sel_edit_categoria_servico",
        )
    )
    cat_sel = mapa_cats[cid_sel]
    qtd_vinc_sel = contagem_por_cat.get(cid_sel, 0)

    ed_cat_key = f"ed_cat_serv_desc_{cid_sel}"
    st.session_state.setdefault(ed_cat_key, cat_sel["descricao"])

    ce1, ce2, ce3 = st.columns([2.6, 1.1, 1.0], vertical_alignment="bottom")
    with ce1:
        ed_cat_desc = st.text_input(
            _label_com_limite("Descrição *", 100),
            max_chars=100,
            key=ed_cat_key,
        )
    with ce2:
        salvar_cat = st.button("💾 Salvar", width="stretch", key=f"btn_salvar_cat_{cid_sel}")
    abrir_del_cat = False
    with ce3:
        if pode_excluir:
            if st.button(
                "🗑️ Excluir",
                width="stretch",
                key=f"btn_excluir_cat_{cid_sel}",
                disabled=qtd_vinc_sel > 0,
                help=(
                    f"Esta categoria possui {qtd_vinc_sel} serviço(s) vinculado(s) e não pode ser excluída."
                    if qtd_vinc_sel > 0
                    else "Excluir esta categoria"
                ),
            ):
                abrir_del_cat = True

    if salvar_cat:
        if not ed_cat_desc.strip():
            st.error("A Descrição da categoria é obrigatória.")
        elif existe_categoria_servico_com_descricao(ed_cat_desc, ignorar_id=cid_sel):
            st.error("Já existe outra categoria com esta mesma Descrição.")
        else:
            try:
                conn = conectar_db()
                conn.execute(
                    "UPDATE categorias_servico SET descricao = ? WHERE id = ?",
                    (ed_cat_desc.strip()[:100], cid_sel),
                )
                conn.commit()
                conn.close()
                st.session_state.pop(ed_cat_key, None)
                st.session_state.msg_sucesso_servico = f"✅ Categoria '{ed_cat_desc.strip()}' atualizada com sucesso!"
                st.rerun()
            except ERROS_INTEGRIDADE:
                st.error("Já existe outra categoria com esta mesma Descrição.")

    if pode_excluir and abrir_del_cat:
        st.session_state["cat_serv_modal_excluir"] = {"id": cid_sel, "descricao": cat_sel["descricao"]}
        _modal_confirmar_exclusao_categoria()
    elif pode_excluir and st.session_state.get("cat_serv_modal_excluir"):
        info_cm = st.session_state.get("cat_serv_modal_excluir") or {}
        if info_cm.get("id") == cid_sel:
            _modal_confirmar_exclusao_categoria()

    df_cats = pd.DataFrame(
        [
            {
                "ID": c["id"],
                "Descrição": c["descricao"],
                "Serviços Vinculados": contagem_por_cat.get(int(c["id"]), 0),
            }
            for c in categorias_lista
        ]
    )
    st.dataframe(
        df_cats,
        width="stretch",
        hide_index=True,
        alt="Lista de categorias de serviços cadastradas",
    )


def _fechar_modal_exclusao_servico():
    st.session_state.pop("serv_modal_excluir", None)


@st.dialog("🗑️ Confirmar exclusão do serviço", on_dismiss=_fechar_modal_exclusao_servico)
def _modal_confirmar_exclusao_servico():
    info = st.session_state.get("serv_modal_excluir")
    if not info:
        st.rerun()
        return

    sid = int(info["id"])
    nome = str(info.get("nome") or "Serviço")

    st.warning(
        f"⚠️ Tem certeza que deseja excluir definitivamente o serviço **#{sid} — {nome}**?\n\n"
        "Esta ação não pode ser desfeita."
    )
    c1, c2 = st.columns([1.4, 1.0])
    with c1:
        if st.button(
            "🗑️ Sim, excluir definitivamente",
            type="primary",
            width="stretch",
            key=f"btn_modal_conf_del_serv_{sid}",
        ):
            em_uso, motivos = verificar_uso_servico(nome)
            if em_uso:
                _fechar_modal_exclusao_servico()
                st.session_state["erro_exclusao_servico"] = (
                    f"🚫 Não é possível excluir '{nome}' pois já foi utilizado em: "
                    + " e ".join(motivos)
                    + "."
                )
                st.rerun()
            else:
                conn = conectar_db()
                conn.execute("DELETE FROM servicos WHERE id = ?", (sid,))
                conn.commit()
                conn.close()
                _fechar_modal_exclusao_servico()
                st.session_state["serv_editar_id_ativo"] = None
                st.session_state.msg_sucesso_servico = f"🗑️ Serviço '{nome}' excluído com sucesso!"
                st.rerun()
    with c2:
        if st.button("Cancelar", width="stretch", key=f"btn_modal_canc_del_serv_{sid}"):
            _fechar_modal_exclusao_servico()
            st.rerun()


def _renderizar_tela_edicao_servico(serv_atual, categorias_lista, pode_excluir=False):
    """Exibe a tela completa de edição/exclusão do serviço selecionado."""
    sid_atual = int(serv_atual["id"])
    nome_original = str(serv_atual.get("nome") or "")
    pref = f"edserv_{sid_atual}"

    col_voltar, col_titulo = st.columns([1.2, 3.8], vertical_alignment="center")
    with col_voltar:
        if st.button("⬅️ Voltar para Listagem", width="stretch", key=f"btn_voltar_lista_serv_{sid_atual}"):
            _fechar_modal_exclusao_servico()
            st.session_state["serv_editar_id_ativo"] = None
            st.rerun()
    with col_titulo:
        st.subheader(f"✏️ Editar / Excluir Serviço — #{sid_atual} {nome_original}")

    if "erro_exclusao_servico" in st.session_state:
        st.error(st.session_state.pop("erro_exclusao_servico"))

    em_uso_atual, motivos_uso = verificar_uso_servico(nome_original)
    if em_uso_atual:
        st.info(
            "ℹ️ Este serviço já está vinculado a "
            + " e ".join(motivos_uso)
            + ". Por segurança, não pode ser excluído — se não quiser mais ofertá-lo, desmarque **Serviço ativo** e salve."
        )
    else:
        st.caption("Altere as informações do serviço abaixo e salve, ou exclua o registro caso não seja mais necessário.")

    mapa_cat_id_desc = {int(c["id"]): c["descricao"] for c in (categorias_lista or [])}
    opcoes_cat_ids = [None] + list(mapa_cat_id_desc.keys())
    cat_id_ini = serv_atual.get("categoria_id")
    if cat_id_ini not in opcoes_cat_ids:
        cat_id_ini = None

    st.session_state.setdefault(f"{pref}_nome", nome_original[:140])
    st.session_state.setdefault(f"{pref}_cat", cat_id_ini)
    if st.session_state[f"{pref}_cat"] not in opcoes_cat_ids:
        st.session_state[f"{pref}_cat"] = None
    st.session_state.setdefault(f"{pref}_valor", float(serv_atual.get("valor_padrao") or 0.0))
    st.session_state.setdefault(f"{pref}_comp", str(serv_atual.get("descricao") or "")[:500])
    st.session_state.setdefault(f"{pref}_ativo", bool(serv_atual.get("ativo", True)))

    with st.container(border=True):
        e1, e2, e3 = st.columns([2.2, 1.3, 1.0])
        with e1:
            ed_nome = st.text_input(
                _label_com_limite("Descrição *", 140),
                max_chars=140,
                key=f"{pref}_nome",
            )
        with e2:
            ed_cat_id = st.selectbox(
                "Categoria",
                opcoes_cat_ids,
                format_func=lambda cid: "Sem categoria" if cid is None else mapa_cat_id_desc.get(cid, "Sem categoria"),
                key=f"{pref}_cat",
            )
        with e3:
            ed_valor = st.number_input(
                "Valor (R$)",
                min_value=0.0,
                step=50.0,
                format="%.2f",
                key=f"{pref}_valor",
            )

        ed_desc = st.text_area(
            _label_com_limite("Complemento", 500),
            max_chars=500,
            height=90,
            key=f"{pref}_comp",
        )
        ed_ativo = st.checkbox("Serviço ativo", key=f"{pref}_ativo")

        b1, b2 = st.columns([2, 1]) if pode_excluir else (st.container(), None)
        with b1:
            salvar_ed = st.button("💾 Salvar Alterações", type="primary", width="stretch", key=f"{pref}_btn_salvar")
        abrir_modal_del = False
        if b2 is not None:
            with b2:
                if st.button(
                    "🗑️ Excluir Serviço",
                    width="stretch",
                    key=f"{pref}_btn_excluir",
                    disabled=em_uso_atual,
                    help=(
                        "Serviço já utilizado em clientes ou propostas não pode ser excluído."
                        if em_uso_atual
                        else "Excluir este serviço do catálogo"
                    ),
                ):
                    abrir_modal_del = True

    if salvar_ed:
        if not ed_nome.strip():
            st.error("A Descrição do serviço é obrigatória.")
        elif existe_servico_com_descricao(ed_nome, ignorar_id=sid_atual):
            st.error("Já existe outro serviço cadastrado com esta mesma Descrição.")
        else:
            try:
                conn = conectar_db()
                conn.execute(
                    """
                    UPDATE servicos
                    SET nome = ?, descricao = ?, valor_padrao = ?, ativo = ?, categoria_id = ?
                    WHERE id = ?
                    """,
                    (
                        ed_nome.strip()[:140],
                        ed_desc.strip()[:500],
                        float(ed_valor or 0.0),
                        1 if ed_ativo else 0,
                        int(ed_cat_id) if ed_cat_id is not None else None,
                        sid_atual,
                    ),
                )
                conn.commit()
                conn.close()
                for k in (f"{pref}_nome", f"{pref}_cat", f"{pref}_valor", f"{pref}_comp", f"{pref}_ativo"):
                    st.session_state.pop(k, None)
                st.session_state["serv_editar_id_ativo"] = None
                st.session_state.msg_sucesso_servico = f"✅ Serviço '{ed_nome.strip()}' atualizado!"
                st.rerun()
            except ERROS_INTEGRIDADE:
                st.error("Já existe outro serviço cadastrado com esta mesma Descrição.")

    if pode_excluir and abrir_modal_del:
        if em_uso_atual:
            st.error(
                "🚫 Não é possível excluir este serviço pois ele já foi utilizado em: "
                + " e ".join(motivos_uso)
                + "."
            )
        else:
            st.session_state["serv_modal_excluir"] = {"id": sid_atual, "nome": nome_original}
            _modal_confirmar_exclusao_servico()
    elif pode_excluir and st.session_state.get("serv_modal_excluir"):
        info_m = st.session_state.get("serv_modal_excluir") or {}
        if info_m.get("id") == sid_atual:
            _modal_confirmar_exclusao_servico()


def renderizar_tela_servicos(pode_editar=True, pode_excluir=False):
    st.title("🛠️ Catálogo de Serviços")
    st.caption("Cadastre, consulte e edite os serviços disponíveis para seleção em Clientes e Propostas.")

    categorias_cadastradas = obter_categorias_servico()
    servicos_all_ini = obter_servicos_cadastrados(apenas_ativos=False)

    if "msg_sucesso_servico" in st.session_state:
        st.success(st.session_state.msg_sucesso_servico)
        st.toast(st.session_state.msg_sucesso_servico)
        del st.session_state.msg_sucesso_servico

    # Se um serviço foi selecionado na listagem e o usuário pode editar, abre a tela de edição/exclusão
    id_serv_ativo = st.session_state.get("serv_editar_id_ativo")
    if id_serv_ativo is not None and pode_editar:
        serv_encontrado = next((s for s in servicos_all_ini if int(s["id"]) == int(id_serv_ativo)), None)
        if serv_encontrado:
            _renderizar_tela_edicao_servico(
                serv_encontrado,
                categorias_lista=categorias_cadastradas,
                pode_excluir=pode_excluir,
            )
            return
        else:
            st.session_state["serv_editar_id_ativo"] = None

    mapa_cat_novo = {int(c["id"]): c["descricao"] for c in categorias_cadastradas}
    opcoes_cat_novo = [None] + list(mapa_cat_novo.keys())

    if pode_editar:
        with st.expander("➕ Cadastrar Novo Serviço", expanded=False):
            with st.form("form_cadastro_servico", clear_on_submit=True):
                s1, s2, s3 = st.columns([2.2, 1.3, 1.0])
                with s1:
                    nome_serv = st.text_input(
                        _label_com_limite("Descrição *", 140),
                        max_chars=140,
                        placeholder="Ex.: LTCAT / Laudo Insalubridade e Periculosidade",
                    )
                with s2:
                    cat_novo_id = st.selectbox(
                        "Categoria",
                        opcoes_cat_novo,
                        format_func=lambda cid: "Sem categoria" if cid is None else mapa_cat_novo.get(cid, "Sem categoria"),
                    )
                with s3:
                    valor_padrao = st.number_input(
                        "Valor (R$)",
                        min_value=0.0,
                        step=50.0,
                        format="%.2f",
                    )

                desc_serv = st.text_area(
                    _label_com_limite("Complemento", 500),
                    max_chars=500,
                    height=80,
                    placeholder="Detalhes técnicos, normas aplicáveis ou observações do serviço...",
                )
                ativo_serv = st.checkbox("Serviço ativo para seleção", value=True)

                if st.form_submit_button("💾 Salvar Serviço", type="primary", width="stretch"):
                    if not nome_serv.strip():
                        st.error("Informe a Descrição do serviço.")
                    elif existe_servico_com_descricao(nome_serv):
                        st.error("Já existe um serviço cadastrado com esta mesma Descrição.")
                    else:
                        try:
                            conn = conectar_db()
                            conn.execute(
                                """
                                INSERT INTO servicos (nome, descricao, valor_padrao, ativo, categoria_id)
                                VALUES (?, ?, ?, ?, ?)
                                """,
                                (
                                    nome_serv.strip()[:140],
                                    desc_serv.strip()[:500],
                                    float(valor_padrao or 0.0),
                                    1 if ativo_serv else 0,
                                    int(cat_novo_id) if cat_novo_id is not None else None,
                                ),
                            )
                            conn.commit()
                            conn.close()
                            st.session_state.msg_sucesso_servico = f"✅ Serviço '{nome_serv.strip()}' cadastrado!"
                            st.rerun()
                        except ERROS_INTEGRIDADE:
                            st.error("Já existe um serviço cadastrado com esta mesma Descrição.")

        with st.expander("📊 Importar Serviços via Excel (.xls / .xlsx)", expanded=False):
            st.caption(
                "Baixe a planilha modelo em branco com as colunas obrigatórias (**Descrição**, **Valor**, **Situação** e **Complemento**). "
                "Não é permitida a importação de serviços com a mesma **Descrição** de um serviço já existente no catálogo."
            )
            modelo_bytes = gerar_planilha_modelo_servicos_bytes()

            st.download_button(
                "📥 Baixar Planilha Modelo em Branco (.xlsx)",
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
                with st.spinner("🔍 Analisando a planilha de serviços, aguarde..."):
                    registros_imp, dup_planilha, erro_imp = ler_planilha_servicos_bytes(
                        arq_excel.getvalue(), arq_excel.name
                    )

                if erro_imp:
                    st.error(erro_imp)
                else:
                    servicos_atuais = obter_servicos_cadastrados(apenas_ativos=False)
                    chaves_existentes = {_normalizar_chave_descricao(s["nome"]) for s in servicos_atuais}

                    registros_novos = [
                        r for r in registros_imp if _normalizar_chave_descricao(r["nome"]) not in chaves_existentes
                    ]
                    registros_bloqueados = [
                        r for r in registros_imp if _normalizar_chave_descricao(r["nome"]) in chaves_existentes
                    ]

                    if dup_planilha:
                        st.warning(
                            "⚠️ Foram encontradas descrições duplicadas dentro da própria planilha (ignoradas): "
                            + "; ".join(dup_planilha[:8])
                            + ("..." if len(dup_planilha) > 8 else "")
                        )

                    if registros_bloqueados:
                        st.warning(
                            f"⛔ **{len(registros_bloqueados)} serviço(s)** já existem no catálogo com a mesma Descrição e **não serão importados**."
                        )

                    st.info(
                        f"**Análise concluída:** {len(registros_imp)} registro(s) analisado(s) — "
                        f"**{len(registros_novos)}** novo(s) serviço(s) pronto(s) para importar e "
                        f"**{len(registros_bloqueados)}** bloqueado(s) por descrição já existente."
                    )

                    df_prev_imp = pd.DataFrame(
                        [
                            {
                                "Descrição": r["nome"],
                                "Valor": formatar_moeda(r["valor_padrao"]),
                                "Situação": "🟢 Ativo" if r["ativo"] else "⚪ Inativo",
                                "Complemento": r["descricao"],
                                "Status Análise": (
                                    "⛔ Já existe (bloqueado)"
                                    if _normalizar_chave_descricao(r["nome"]) in chaves_existentes
                                    else "✅ Incluir"
                                ),
                            }
                            for r in registros_imp
                        ]
                    )
                    st.dataframe(
                        df_prev_imp,
                        width="stretch",
                        hide_index=True,
                        alt="Pré-visualização da análise de importação de serviços",
                    )

                    if not registros_novos:
                        st.error(
                            "⛔ Importação bloqueada: todos os serviços da planilha possuem Descrição já existente no catálogo."
                        )
                    else:
                        if st.button(
                            f"✅ Confirmar Importação ({len(registros_novos)} novo(s) serviço(s))",
                            type="primary",
                            width="stretch",
                            key="btn_confirmar_import_servicos",
                        ):
                            barra = st.progress(0, text="⏳ Iniciando importação dos serviços...")

                            def _atualizar_barra(atual, tot, nome_item):
                                pct = int(round((atual / float(tot)) * 100))
                                barra.progress(
                                    min(100, max(0, pct)),
                                    text=f"⏳ Importando ({atual}/{tot}): {nome_item[:50]}",
                                )

                            inc, bloq = importar_servicos_em_massa(registros_novos, callback_progresso=_atualizar_barra)
                            barra.progress(100, text="✅ Importação concluída!")
                            st.session_state["serv_upload_nonce"] += 1
                            msg_res = f"✅ Importação concluída: {inc} serviço(s) incluído(s)!"
                            if bloq or registros_bloqueados:
                                tot_bloq = len(bloq) + len(registros_bloqueados)
                                msg_res += f" ({tot_bloq} ignorado(s) por descrição já existente)."
                            st.session_state.msg_sucesso_servico = msg_res
                            st.rerun()

        with st.expander("🏷️ Categorias de Serviços", expanded=False):
            _renderizar_gestao_categorias_servico(
                categorias_lista=categorias_cadastradas,
                servicos_lista=servicos_all_ini,
                pode_excluir=pode_excluir,
            )

    st.divider()
    st.subheader("📋 Serviços Cadastrados")
    if pode_editar:
        st.caption("Clique na caixa de seleção à esquerda de um serviço na listagem para abrir a tela de edição/exclusão.")

    c_busca, c_cat_f, c_status = st.columns([2.2, 1.3, 1.1])
    with c_busca:
        termo_busca = st.text_input(
            _label_com_limite("Buscar serviço por descrição ou complemento", 120),
            max_chars=120,
            key="busca_catalogo_servicos",
        )
    with c_cat_f:
        opcoes_filtro_cat = ["Todas", "Sem categoria"] + [c["descricao"] for c in categorias_cadastradas]
        filtro_categoria = st.selectbox(
            "Categoria",
            opcoes_filtro_cat,
            index=0,
            key="filtro_categoria_servicos",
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
            | df_serv["categoria"].fillna("").str.lower().str.contains(t, regex=False)
        ]

    if filtro_categoria == "Sem categoria":
        df_serv = df_serv[df_serv["categoria"].fillna("") == ""]
    elif filtro_categoria != "Todas":
        df_serv = df_serv[df_serv["categoria"].fillna("") == filtro_categoria]

    if filtro_situacao == "Ativos":
        df_serv = df_serv[df_serv["ativo"] == True]
    elif filtro_situacao == "Inativos":
        df_serv = df_serv[df_serv["ativo"] == False]

    if df_serv.empty:
        st.warning("Nenhum serviço encontrado com os filtros aplicados.")
        return

    df_view = df_serv.copy()
    df_view["Categoria"] = df_view["categoria"].apply(lambda c: c if str(c or "").strip() else "—")
    df_view["Valor"] = df_view["valor_padrao"].apply(formatar_moeda)
    df_view["Situação"] = df_view["ativo"].apply(lambda x: "🟢 Ativo" if x else "⚪ Inativo")

    df_tabela_pronta = df_view[["id", "nome", "Categoria", "Valor", "Situação", "descricao"]].rename(
        columns={
            "id": "ID",
            "nome": "Descrição",
            "descricao": "Complemento",
        }
    )

    evento = st.dataframe(
        df_tabela_pronta,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="tabela_servicos_selecao",
        alt="Listagem de serviços cadastrados",
    )
    linhas_sel = getattr(getattr(evento, "selection", None), "rows", []) or []
    if linhas_sel and pode_editar:
        idx_linha = linhas_sel[0]
        if 0 <= idx_linha < len(df_serv):
            sid_escolhido = int(df_serv.iloc[idx_linha]["id"])
            _fechar_modal_exclusao_servico()
            for suf in ("nome", "cat", "valor", "comp", "ativo"):
                st.session_state.pop(f"edserv_{sid_escolhido}_{suf}", None)
            st.session_state["serv_editar_id_ativo"] = sid_escolhido
            st.rerun()
