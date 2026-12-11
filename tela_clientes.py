from datetime import date
import pandas as pd
import streamlit as st
from database import (
    conectar_db,
    obter_colunas_tabela,
    ERROS_INTEGRIDADE,
    CATEGORIAS_CLIENTE,
    STATUS_CLIENTE,
    ETAPAS_FUNIL,
    obter_opcoes_servicos_nomes,
)
from utils import (
    limpar_numeros,
    formatar_cep,
    formatar_cnpj,
    formatar_cpf,
    formatar_telefone,
    formatar_moeda,
    validar_cnpj_algoritmo,
    formatar_cnaes_api,
    consultar_cep_api,
    consultar_cnpj_api,
    converter_str_data,
    avaliar_status_followup,
)


def _label_com_limite(titulo, limite):
    """Monta o rótulo exibindo o limite máximo de caracteres ao lado do nome do campo."""
    return f"{titulo} (máx. {limite} caracteres)"


def _garantir_coluna_observacoes(conn):
    colunas = obter_colunas_tabela(conn, "clientes")
    if "observacoes" not in colunas:
        conn.execute("ALTER TABLE clientes ADD COLUMN observacoes TEXT DEFAULT ''")
        conn.commit()


def _limpar_estado_prefixo(prefixo):
    chaves = [k for k in list(st.session_state.keys()) if str(k).startswith(f"{prefixo}_")]
    for k in chaves:
        del st.session_state[k]


def _limpar_campos_cadastro_cliente():
    chaves_form = [
        "cli_consulta_cnpj",
        "cli_cnpj",
        "cli_razao_social",
        "cli_nome_fantasia",
        "cli_responsavel",
        "cli_cpf_resp",
        "cli_telefone",
        "cli_email",
        "cli_cep",
        "cli_logradouro",
        "cli_numero",
        "cli_complemento",
        "cli_bairro",
        "cli_cidade",
        "cli_uf",
        "cli_cnae_prin",
        "cli_cnaes_sec",
        "cli_observacoes",
        "cli_categoria",
        "cli_status",
        "cli_etapa",
        "cli_valor_est",
        "cli_servico_int",
        "cli_prox_contato",
        "_msg_consulta_cnpj_cli",
        "_msg_consulta_cep_cli",
        "_ultimo_cnpj_consultado",
    ]
    for chave in chaves_form:
        if chave in st.session_state:
            del st.session_state[chave]


def _formatar_cpf_em_chave(chave):
    val = st.session_state.get(chave, "")
    if val:
        st.session_state[chave] = formatar_cpf(val)[:14]


def _formatar_cep_em_chave(chave):
    val = st.session_state.get(chave, "")
    if val:
        st.session_state[chave] = formatar_cep(val)[:9]


def _executar_consulta_cnpj_cadastro(cnpj_raw):
    cnpj_limpo = limpar_numeros(cnpj_raw)
    cnpj_fmt = formatar_cnpj(cnpj_limpo)[:18] if cnpj_limpo else ""
    st.session_state["cli_consulta_cnpj"] = cnpj_fmt
    if len(cnpj_limpo) != 14:
        st.session_state["_msg_consulta_cnpj_cli"] = ("error", "Informe os 14 dígitos do CNPJ para consultar.")
        return
    dados_cnpj, erro_cnpj = consultar_cnpj_api(cnpj_fmt)
    if dados_cnpj:
        _preencher_campos_com_api(dados_cnpj, cnpj_fmt)
        st.session_state["_ultimo_cnpj_consultado"] = cnpj_limpo
        st.session_state["_msg_consulta_cnpj_cli"] = ("success", "Dados do CNPJ carregados nos campos abaixo!")
    else:
        st.session_state["_msg_consulta_cnpj_cli"] = ("error", erro_cnpj or "Não foi possível consultar o CNPJ.")


def _ao_clicar_consultar_cnpj():
    _executar_consulta_cnpj_cadastro(st.session_state.get("cli_consulta_cnpj", ""))


def _ao_alterar_cnpj_consulta():
    valor_raw = st.session_state.get("cli_consulta_cnpj", "")
    cnpj_limpo = limpar_numeros(valor_raw)
    if len(cnpj_limpo) == 14:
        st.session_state["cli_consulta_cnpj"] = formatar_cnpj(cnpj_limpo)[:18]
        _executar_consulta_cnpj_cadastro(cnpj_limpo)
    elif cnpj_limpo:
        st.session_state["cli_consulta_cnpj"] = formatar_cnpj(cnpj_limpo)[:18]


def _executar_busca_cep_em_prefixo(prefixo, msg_key):
    cep_raw = st.session_state.get(f"{prefixo}_cep", "")
    cep_limpo = limpar_numeros(cep_raw)
    if cep_limpo:
        st.session_state[f"{prefixo}_cep"] = formatar_cep(cep_limpo)[:9]
    dados_cep, erro_cep = consultar_cep_api(cep_raw)
    if dados_cep:
        st.session_state[f"{prefixo}_cep"] = formatar_cep(dados_cep.get("cep") or cep_raw)[:9]
        st.session_state[f"{prefixo}_logradouro"] = (dados_cep.get("logradouro") or "")[:160]
        st.session_state[f"{prefixo}_bairro"] = (dados_cep.get("bairro") or "")[:100]
        st.session_state[f"{prefixo}_cidade"] = (dados_cep.get("cidade") or "")[:100]
        st.session_state[f"{prefixo}_uf"] = (dados_cep.get("uf") or "RS")[:2]
        if dados_cep.get("complemento"):
            st.session_state[f"{prefixo}_complemento"] = (dados_cep.get("complemento") or "")[:100]
        st.session_state[msg_key] = ("success", "Endereço preenchido a partir do CEP!")
    else:
        st.session_state[msg_key] = ("warning", erro_cep or "CEP não localizado.")


def _preencher_campos_com_api(dados_api, cnpj_informado):
    cnpj_fmt = formatar_cnpj(cnpj_informado)
    razao = (dados_api.get("razao_social") or "").strip()[:160]
    fantasia = (dados_api.get("nome_fantasia") or razao).strip()[:140]
    telefone_fmt = formatar_telefone(dados_api.get("ddd_telefone_1") or "")[:16]
    email = (dados_api.get("email") or "").strip()[:120]
    cep_fmt = formatar_cep(dados_api.get("cep") or "")[:9]

    tipo_log = (dados_api.get("descricao_tipo_de_logradouro") or "").strip()
    log_raw = (dados_api.get("logradouro") or "").strip()
    logradouro = (
        f"{tipo_log} {log_raw}".strip()[:160]
        if tipo_log and not log_raw.lower().startswith(tipo_log.lower())
        else log_raw[:160]
    )
    numero = str(dados_api.get("numero") or "").strip()[:20]
    complemento = str(dados_api.get("complemento") or "").strip()[:100]
    bairro = str(dados_api.get("bairro") or "").strip()[:100]
    cidade = str(dados_api.get("municipio") or "").strip()[:100]
    uf = str(dados_api.get("uf") or "RS").strip().upper()[:2]

    cnae_prin, cnaes_sec = formatar_cnaes_api(dados_api)

    responsavel_sugerido = ""
    qsa = dados_api.get("qsa") or []
    if isinstance(qsa, list) and len(qsa) > 0 and isinstance(qsa[0], dict):
        responsavel_sugerido = (qsa[0].get("nome_socio") or "").strip()[:100]

    st.session_state["cli_cnpj"] = cnpj_fmt
    st.session_state["cli_razao_social"] = razao
    st.session_state["cli_nome_fantasia"] = fantasia
    if telefone_fmt:
        st.session_state["cli_telefone"] = telefone_fmt
    if email:
        st.session_state["cli_email"] = email
    if cep_fmt:
        st.session_state["cli_cep"] = cep_fmt
    if logradouro:
        st.session_state["cli_logradouro"] = logradouro
    if numero:
        st.session_state["cli_numero"] = numero
    if complemento:
        st.session_state["cli_complemento"] = complemento
    if bairro:
        st.session_state["cli_bairro"] = bairro
    if cidade:
        st.session_state["cli_cidade"] = cidade
    if uf:
        st.session_state["cli_uf"] = uf
    if responsavel_sugerido and not st.session_state.get("cli_responsavel"):
        st.session_state["cli_responsavel"] = responsavel_sugerido

    st.session_state["cli_cnae_prin"] = cnae_prin[:220]
    st.session_state["cli_cnaes_sec"] = cnaes_sec[:1000]


def _renderizar_tela_edicao_cliente(cli_atual, opcoes_servicos, pode_excluir=False):
    """Exibe a tela completa de edição/exclusão do cadastro do cliente selecionado."""
    cid_atual = int(cli_atual["id"])
    pref = f"edcli_{cid_atual}"
    msg_cep_key = f"_msg_cep_{pref}"

    col_voltar, col_titulo = st.columns([1.2, 3.8], vertical_alignment="center")
    with col_voltar:
        if st.button("⬅️ Voltar para Listagem", width="stretch", key=f"btn_voltar_lista_{cid_atual}"):
            _limpar_estado_prefixo(pref)
            st.session_state.pop(msg_cep_key, None)
            st.session_state["cli_editar_id_ativo"] = None
            st.rerun()
    with col_titulo:
        st.subheader(f"✏️ Editar / Excluir Cadastro — #{cid_atual} {cli_atual.get('razao_social') or ''}")

    st.caption("Altere qualquer informação do cadastro abaixo e clique em Salvar Alterações, ou exclua o registro.")

    opcoes_ed_serv = list(opcoes_servicos)
    serv_atual = str(cli_atual.get("servico_interesse") or "")
    if serv_atual and serv_atual not in opcoes_ed_serv:
        opcoes_ed_serv.insert(0, serv_atual)

    # Inicializa estado dos campos da edição uma única vez por cliente aberto
    init_key = f"{pref}_init"
    if init_key not in st.session_state:
        st.session_state[f"{pref}_cnpj"] = formatar_cnpj(cli_atual.get("cnpj") or "")[:18]
        st.session_state[f"{pref}_razao"] = str(cli_atual.get("razao_social") or "")[:160]
        st.session_state[f"{pref}_fantasia"] = str(cli_atual.get("nome_fantasia") or "")[:140]
        st.session_state[f"{pref}_resp"] = str(cli_atual.get("responsavel_pf") or "")[:100]
        st.session_state[f"{pref}_cpf_resp"] = formatar_cpf(cli_atual.get("cpf_responsavel") or "")[:14]
        st.session_state[f"{pref}_tel"] = formatar_telefone(cli_atual.get("telefone") or "")[:16]
        st.session_state[f"{pref}_email"] = str(cli_atual.get("email") or "")[:120]
        st.session_state[f"{pref}_cat"] = (
            cli_atual["categoria"] if cli_atual.get("categoria") in CATEGORIAS_CLIENTE else CATEGORIAS_CLIENTE[0]
        )
        st.session_state[f"{pref}_status"] = (
            cli_atual["status_cliente"] if cli_atual.get("status_cliente") in STATUS_CLIENTE else STATUS_CLIENTE[0]
        )
        st.session_state[f"{pref}_prox_dt"] = converter_str_data(cli_atual.get("proximo_contato") or "") or date.today()
        st.session_state[f"{pref}_cep"] = formatar_cep(cli_atual.get("cep") or "")[:9]
        st.session_state[f"{pref}_logradouro"] = str(cli_atual.get("logradouro") or "")[:160]
        st.session_state[f"{pref}_numero"] = str(cli_atual.get("numero") or "")[:20]
        st.session_state[f"{pref}_complemento"] = str(cli_atual.get("complemento") or "")[:100]
        st.session_state[f"{pref}_bairro"] = str(cli_atual.get("bairro") or "")[:100]
        st.session_state[f"{pref}_cidade"] = str(cli_atual.get("cidade") or "")[:100]
        st.session_state[f"{pref}_uf"] = str(cli_atual.get("uf") or "")[:2]
        st.session_state[f"{pref}_cnae_prin"] = str(cli_atual.get("cnae_principal") or "")[:220]
        st.session_state[f"{pref}_cnaes_sec"] = str(cli_atual.get("cnaes_secundarios") or "")[:1000]
        st.session_state[f"{pref}_obs"] = str(cli_atual.get("observacoes") or "")[:1000]
        st.session_state[f"{pref}_etapa"] = (
            cli_atual["etapa_funil"] if cli_atual.get("etapa_funil") in ETAPAS_FUNIL else ETAPAS_FUNIL[0]
        )
        st.session_state[f"{pref}_valor"] = float(cli_atual.get("valor_estimado") or 0.0)
        st.session_state[f"{pref}_serv"] = serv_atual if serv_atual in opcoes_ed_serv else opcoes_ed_serv[0]
        st.session_state[init_key] = True

    # --- 1. DADOS DA EMPRESA E CONTATO ---
    with st.container(border=True):
        st.markdown("##### 🏢 Dados da Empresa e Contato")
        l1_c1, l1_c2, l1_c3 = st.columns([1.4, 2.2, 1.8])
        with l1_c1:
            ed_cnpj = st.text_input(_label_com_limite("CNPJ *", 18), max_chars=18, key=f"{pref}_cnpj")
        with l1_c2:
            ed_razao = st.text_input(_label_com_limite("Razão Social *", 160), max_chars=160, key=f"{pref}_razao")
        with l1_c3:
            ed_fantasia = st.text_input(_label_com_limite("Nome Fantasia", 140), max_chars=140, key=f"{pref}_fantasia")

        l2_c1, l2_c2, l2_c3, l2_c4 = st.columns([1.8, 1.3, 1.4, 1.6])
        with l2_c1:
            ed_resp = st.text_input(_label_com_limite("Responsável *", 100), max_chars=100, key=f"{pref}_resp")
        with l2_c2:
            ed_cpf_resp = st.text_input(
                _label_com_limite("CPF Responsável", 14),
                max_chars=14,
                placeholder="000.000.000-00",
                key=f"{pref}_cpf_resp",
                on_change=_formatar_cpf_em_chave,
                args=(f"{pref}_cpf_resp",),
            )
        with l2_c3:
            ed_tel = st.text_input(_label_com_limite("Telefone", 16), max_chars=16, key=f"{pref}_tel")
        with l2_c4:
            ed_email = st.text_input(_label_com_limite("E-mail", 120), max_chars=120, key=f"{pref}_email")

        l3_c1, l3_c2, l3_c3 = st.columns([1.4, 1.4, 1.4])
        with l3_c1:
            ed_cat = st.selectbox("Categoria *", CATEGORIAS_CLIENTE, key=f"{pref}_cat")
        with l3_c2:
            ed_status = st.selectbox("Status *", STATUS_CLIENTE, key=f"{pref}_status")
        with l3_c3:
            ed_prox_dt = st.date_input("Próximo Contato", format="DD/MM/YYYY", key=f"{pref}_prox_dt")

    # --- 2. ENDEREÇO (COM BUSCAR CEP AO LADO DO CAMPO CEP) ---
    with st.container(border=True):
        st.markdown("##### 📍 Endereço")
        l5_c1, l5_btn, l5_c2, l5_c3 = st.columns([1.15, 0.95, 2.3, 0.85], vertical_alignment="bottom")
        with l5_c1:
            ed_cep = st.text_input(
                _label_com_limite("CEP", 9),
                max_chars=9,
                placeholder="00000-000",
                key=f"{pref}_cep",
                on_change=_formatar_cep_em_chave,
                args=(f"{pref}_cep",),
            )
        with l5_btn:
            st.button(
                "📍 Buscar CEP",
                width="stretch",
                key=f"btn_ed_cep_{cid_atual}",
                on_click=_executar_busca_cep_em_prefixo,
                args=(pref, msg_cep_key),
            )
        with l5_c2:
            ed_logradouro = st.text_input(
                _label_com_limite("Logradouro", 160), max_chars=160, key=f"{pref}_logradouro"
            )
        with l5_c3:
            ed_numero = st.text_input(_label_com_limite("Número", 20), max_chars=20, key=f"{pref}_numero")

        msg_cep_ed = st.session_state.pop(msg_cep_key, None)
        if msg_cep_ed:
            tipo_m, txt_m = msg_cep_ed
            if tipo_m == "success":
                st.success(txt_m)
            else:
                st.warning(txt_m)

        l6_c0, l6_c1, l6_c2, l6_c3 = st.columns([1.4, 1.5, 1.5, 0.7])
        with l6_c0:
            ed_complemento = st.text_input(
                _label_com_limite("Complemento", 100), max_chars=100, key=f"{pref}_complemento"
            )
        with l6_c1:
            ed_bairro = st.text_input(_label_com_limite("Bairro", 100), max_chars=100, key=f"{pref}_bairro")
        with l6_c2:
            ed_cidade = st.text_input(_label_com_limite("Cidade", 100), max_chars=100, key=f"{pref}_cidade")
        with l6_c3:
            ed_uf = st.text_input(_label_com_limite("UF", 2), max_chars=2, key=f"{pref}_uf")

    # --- 3. CNAE E OBSERVAÇÕES ---
    with st.container(border=True):
        st.markdown("##### 🏭 Atividades Econômicas (CNAE) e Observações")
        ed_cnae_prin = st.text_input(
            _label_com_limite("CNAE Principal", 220), max_chars=220, key=f"{pref}_cnae_prin"
        )
        ed_cnaes_sec = st.text_area(
            _label_com_limite("CNAEs Secundários", 1000), max_chars=1000, height=80, key=f"{pref}_cnaes_sec"
        )
        ed_obs = st.text_area(
            _label_com_limite("Observações", 1000), max_chars=1000, height=95, key=f"{pref}_obs"
        )

    # --- 4. INFORMAÇÕES COMERCIAIS (NO FINAL DA TELA) ---
    with st.container(border=True):
        st.markdown("##### 💼 Informações Comerciais (Funil de Vendas)")
        lc1, lc2, lc3 = st.columns([1.5, 1.2, 2.0])
        with lc1:
            ed_etapa = st.selectbox("Etapa do Funil", ETAPAS_FUNIL, key=f"{pref}_etapa")
        with lc2:
            ed_valor = st.number_input(
                "Valor Estimado (R$)",
                min_value=0.0,
                step=100.0,
                format="%.2f",
                key=f"{pref}_valor",
            )
        with lc3:
            ed_serv = st.selectbox("Serviço de Interesse", opcoes_ed_serv, key=f"{pref}_serv")

    col_btn_alt, col_btn_exc = st.columns([2, 1]) if pode_excluir else (st.container(), None)
    with col_btn_alt:
        salvar_alt = st.button("💾 Salvar Alterações", type="primary", width="stretch", key=f"{pref}_btn_salvar")
    excluir_cli = False
    if col_btn_exc is not None:
        with col_btn_exc:
            excluir_cli = st.button("🗑️ Excluir Cliente", width="stretch", key=f"{pref}_btn_excluir")

    if salvar_alt:
        cnpj_limpo_ed = limpar_numeros(ed_cnpj)
        cpf_limpo_ed = limpar_numeros(ed_cpf_resp)
        if not validar_cnpj_algoritmo(cnpj_limpo_ed):
            st.error("CNPJ inválido. Verifique os 14 dígitos.")
        elif ed_cpf_resp.strip() and len(cpf_limpo_ed) != 11:
            st.error("CPF do Responsável inválido. Informe os 11 dígitos no formato 000.000.000-00.")
        elif not ed_razao.strip() or not ed_resp.strip():
            st.error("Razão Social e Responsável são obrigatórios.")
        else:
            try:
                conn = conectar_db()
                _garantir_coluna_observacoes(conn)
                conn.execute(
                    """
                    UPDATE clientes
                    SET cnpj = ?, razao_social = ?, nome_fantasia = ?,
                        responsavel_pf = ?, cpf_responsavel = ?, telefone = ?,
                        email = ?, cep = ?, logradouro = ?, numero = ?,
                        complemento = ?, bairro = ?, cidade = ?, uf = ?,
                        categoria = ?, status_cliente = ?, cnae_principal = ?,
                        cnaes_secundarios = ?, etapa_funil = ?, valor_estimado = ?,
                        servico_interesse = ?, proximo_contato = ?, observacoes = ?
                    WHERE id = ?
                    """,
                    (
                        formatar_cnpj(cnpj_limpo_ed),
                        ed_razao.strip()[:160],
                        (ed_fantasia or ed_razao).strip()[:140],
                        ed_resp.strip()[:100],
                        formatar_cpf(cpf_limpo_ed)[:14] if cpf_limpo_ed else "",
                        formatar_telefone(ed_tel)[:16],
                        ed_email.strip()[:120],
                        formatar_cep(ed_cep)[:9],
                        ed_logradouro.strip()[:160],
                        ed_numero.strip()[:20],
                        ed_complemento.strip()[:100],
                        ed_bairro.strip()[:100],
                        ed_cidade.strip()[:100],
                        ed_uf.strip().upper()[:2],
                        ed_cat,
                        ed_status,
                        ed_cnae_prin.strip()[:220],
                        ed_cnaes_sec.strip()[:1000],
                        ed_etapa,
                        float(ed_valor or 0.0),
                        ed_serv,
                        ed_prox_dt.strftime("%d/%m/%Y") if ed_prox_dt else "",
                        ed_obs.strip()[:1000],
                        cid_atual,
                    ),
                )
                conn.commit()
                conn.close()
                _limpar_estado_prefixo(pref)
                st.session_state.pop(msg_cep_key, None)
                st.session_state["cli_editar_id_ativo"] = None
                st.session_state.msg_sucesso_cliente = f"✅ Cliente '{ed_razao.strip()}' atualizado com sucesso!"
                st.rerun()
            except ERROS_INTEGRIDADE:
                st.error("Este CNPJ já está sendo usado por outro cliente.")

    if excluir_cli and pode_excluir:
        try:
            conn = conectar_db()
            conn.execute("DELETE FROM clientes WHERE id = ?", (cid_atual,))
            conn.commit()
            conn.close()
            _limpar_estado_prefixo(pref)
            st.session_state.pop(msg_cep_key, None)
            st.session_state["cli_editar_id_ativo"] = None
            st.session_state.msg_sucesso_cliente = "🗑️ Cliente excluído com sucesso!"
            st.rerun()
        except ERROS_INTEGRIDADE:
            st.error("Não é possível excluir este cliente pois ele possui atividades, propostas ou checklists vinculados.")


def renderizar_tela_clientes(pode_editar=True, pode_excluir=False):
    st.title("🏢 Clientes (Consulta e Cadastro)")

    conn = conectar_db()
    _garantir_coluna_observacoes(conn)
    conn.close()

    opcoes_servicos = obter_opcoes_servicos_nomes(apenas_ativos=True)

    if "msg_sucesso_cliente" in st.session_state:
        st.success(st.session_state.msg_sucesso_cliente)
        st.toast(st.session_state.msg_sucesso_cliente)
        del st.session_state.msg_sucesso_cliente

    # Se um cliente foi selecionado na listagem e o usuário pode editar, abre a tela de edição/exclusão
    id_editar_ativo = st.session_state.get("cli_editar_id_ativo")
    if id_editar_ativo is not None and pode_editar:
        conn = conectar_db()
        df_um = pd.read_sql_query("SELECT * FROM clientes WHERE id = ?", conn, params=(int(id_editar_ativo),))
        conn.close()
        if not df_um.empty:
            _renderizar_tela_edicao_cliente(dict(df_um.iloc[0]), opcoes_servicos, pode_excluir=pode_excluir)
            return
        else:
            st.session_state["cli_editar_id_ativo"] = None

    if pode_editar:
        with st.expander("➕ Cadastrar Novo Cliente", expanded=False):
            st.caption("Consulte o CNPJ na Receita Federal para autopreenchimento ou preencha os dados manualmente abaixo.")

            # --- CONSULTA DE CNPJ (APENAS CNPJ NO TOPO) ---
            st.session_state.setdefault("cli_consulta_cnpj", "")
            if st.session_state["cli_consulta_cnpj"]:
                st.session_state["cli_consulta_cnpj"] = formatar_cnpj(st.session_state["cli_consulta_cnpj"])[:18]

            c_cnpj_inp, c_cnpj_btn1, c_cnpj_btn2 = st.columns([2.4, 1.15, 1.05], vertical_alignment="bottom")
            with c_cnpj_inp:
                st.text_input(
                    _label_com_limite("CNPJ para consulta (digite os 14 dígitos e pressione Enter)", 18),
                    max_chars=18,
                    placeholder="00.000.000/0000-00",
                    key="cli_consulta_cnpj",
                    on_change=_ao_alterar_cnpj_consulta,
                )
            with c_cnpj_btn1:
                st.button(
                    "🔎 Consultar CNPJ",
                    width="stretch",
                    key="btn_consultar_cnpj_cli",
                    on_click=_ao_clicar_consultar_cnpj,
                )
            with c_cnpj_btn2:
                st.button(
                    "🧹 Limpar Campos",
                    width="stretch",
                    key="btn_limpar_campos_cli",
                    on_click=_limpar_campos_cadastro_cliente,
                )

            msg_cnpj_cli = st.session_state.pop("_msg_consulta_cnpj_cli", None)
            if msg_cnpj_cli:
                tipo_msg, txt_msg = msg_cnpj_cli
                if tipo_msg == "success":
                    st.success(txt_msg)
                else:
                    st.error(txt_msg)

            st.divider()

            # --- 1. DADOS DA EMPRESA E CONTATO ---
            with st.container(border=True):
                st.markdown("##### 🏢 Dados da Empresa e Contato")
                l1_c1, l1_c2, l1_c3 = st.columns([1.4, 2.2, 1.8])
                with l1_c1:
                    cnpj_val = st.text_input(
                        _label_com_limite("CNPJ *", 18),
                        max_chars=18,
                        placeholder="00.000.000/0000-00",
                        key="cli_cnpj",
                    )
                with l1_c2:
                    razao_social = st.text_input(
                        _label_com_limite("Razão Social *", 160),
                        max_chars=160,
                        placeholder="Nome empresarial completo",
                        key="cli_razao_social",
                    )
                with l1_c3:
                    nome_fantasia = st.text_input(
                        _label_com_limite("Nome Fantasia", 140),
                        max_chars=140,
                        placeholder="Nome comercial",
                        key="cli_nome_fantasia",
                    )

                l2_c1, l2_c2, l2_c3, l2_c4 = st.columns([1.8, 1.3, 1.4, 1.6])
                with l2_c1:
                    responsavel_pf = st.text_input(
                        _label_com_limite("Responsável *", 100),
                        max_chars=100,
                        placeholder="Nome do responsável",
                        key="cli_responsavel",
                    )
                if st.session_state.get("cli_cpf_resp"):
                    st.session_state["cli_cpf_resp"] = formatar_cpf(st.session_state["cli_cpf_resp"])[:14]

                with l2_c2:
                    cpf_responsavel = st.text_input(
                        _label_com_limite("CPF Responsável", 14),
                        max_chars=14,
                        placeholder="000.000.000-00",
                        key="cli_cpf_resp",
                        on_change=_formatar_cpf_em_chave,
                        args=("cli_cpf_resp",),
                    )
                with l2_c3:
                    telefone = st.text_input(
                        _label_com_limite("Telefone", 16),
                        max_chars=16,
                        placeholder="(99)99999-9999",
                        key="cli_telefone",
                    )
                with l2_c4:
                    email = st.text_input(
                        _label_com_limite("E-mail", 120),
                        max_chars=120,
                        placeholder="contato@empresa.com.br",
                        key="cli_email",
                    )

                l3_c1, l3_c2, l3_c3 = st.columns([1.4, 1.4, 1.4])
                with l3_c1:
                    categoria = st.selectbox("Categoria *", CATEGORIAS_CLIENTE, index=0, key="cli_categoria")
                with l3_c2:
                    status_cliente = st.selectbox("Status *", STATUS_CLIENTE, index=0, key="cli_status")
                with l3_c3:
                    proximo_contato_dt = st.date_input(
                        "Próximo Contato",
                        value=date.today(),
                        format="DD/MM/YYYY",
                        key="cli_prox_contato",
                    )

            # --- 2. ENDEREÇO (COM BUSCAR CEP AO LADO DO CAMPO CEP) ---
            with st.container(border=True):
                st.markdown("##### 📍 Endereço")
                l5_c1, l5_btn, l5_c2, l5_c3 = st.columns([1.15, 0.95, 2.3, 0.85], vertical_alignment="bottom")
                with l5_c1:
                    cep = st.text_input(
                        _label_com_limite("CEP", 9),
                        max_chars=9,
                        placeholder="00000-000",
                        key="cli_cep",
                        on_change=_formatar_cep_em_chave,
                        args=("cli_cep",),
                    )
                with l5_btn:
                    st.button(
                        "📍 Buscar CEP",
                        width="stretch",
                        key="btn_buscar_cep_cli",
                        on_click=_executar_busca_cep_em_prefixo,
                        args=("cli", "_msg_consulta_cep_cli"),
                    )
                with l5_c2:
                    logradouro = st.text_input(
                        _label_com_limite("Logradouro", 160),
                        max_chars=160,
                        placeholder="Rua, avenida, estrada...",
                        key="cli_logradouro",
                    )
                with l5_c3:
                    numero = st.text_input(
                        _label_com_limite("Número", 20),
                        max_chars=20,
                        placeholder="123",
                        key="cli_numero",
                    )

                msg_cep_cli = st.session_state.pop("_msg_consulta_cep_cli", None)
                if msg_cep_cli:
                    tipo_mc, txt_mc = msg_cep_cli
                    if tipo_mc == "success":
                        st.success(txt_mc)
                    else:
                        st.warning(txt_mc)

                l6_c0, l6_c1, l6_c2, l6_c3 = st.columns([1.4, 1.5, 1.5, 0.7])
                with l6_c0:
                    complemento = st.text_input(
                        _label_com_limite("Complemento", 100),
                        max_chars=100,
                        placeholder="Sala, bloco, galpão...",
                        key="cli_complemento",
                    )
                with l6_c1:
                    bairro = st.text_input(
                        _label_com_limite("Bairro", 100),
                        max_chars=100,
                        key="cli_bairro",
                    )
                with l6_c2:
                    cidade = st.text_input(
                        _label_com_limite("Cidade", 100),
                        max_chars=100,
                        key="cli_cidade",
                    )
                with l6_c3:
                    uf = st.text_input(
                        _label_com_limite("UF", 2),
                        max_chars=2,
                        key="cli_uf",
                    )

            # --- 3. CNAE E OBSERVAÇÕES ---
            with st.container(border=True):
                st.markdown("##### 🏭 Atividades Econômicas (CNAE) e Observações")
                cnae_principal = st.text_input(
                    _label_com_limite("CNAE Principal", 220),
                    max_chars=220,
                    key="cli_cnae_prin",
                )
                cnaes_secundarios = st.text_area(
                    _label_com_limite("CNAEs Secundários", 1000),
                    max_chars=1000,
                    height=80,
                    key="cli_cnaes_sec",
                )
                observacoes = st.text_area(
                    _label_com_limite("Observações", 1000),
                    max_chars=1000,
                    height=95,
                    placeholder="Informações complementares sobre o cliente, particularidades, acordos ou anotações gerais...",
                    key="cli_observacoes",
                )

            # --- 4. INFORMAÇÕES COMERCIAIS (NO FINAL DA TELA) ---
            with st.container(border=True):
                st.markdown("##### 💼 Informações Comerciais (Funil de Vendas)")
                lc1, lc2, lc3 = st.columns([1.5, 1.2, 2.0])
                with lc1:
                    etapa_funil = st.selectbox("Etapa do Funil", ETAPAS_FUNIL, index=0, key="cli_etapa")
                with lc2:
                    valor_estimado = st.number_input(
                        "Valor Estimado (R$)",
                        min_value=0.0,
                        step=100.0,
                        format="%.2f",
                        key="cli_valor_est",
                    )
                with lc3:
                    servico_interesse = st.selectbox(
                        "Serviço de Interesse",
                        opcoes_servicos,
                        index=0,
                        key="cli_servico_int",
                    )

            if st.button("💾 Salvar Cliente", type="primary", width="stretch", key="btn_salvar_novo_cliente"):
                cnpj_limpo = limpar_numeros(cnpj_val)
                cnpj_fmt_final = formatar_cnpj(cnpj_limpo)
                cpf_limpo = limpar_numeros(cpf_responsavel)
                cpf_fmt_final = formatar_cpf(cpf_limpo)[:14] if cpf_limpo else ""
                telefone_fmt_final = formatar_telefone(telefone)
                cep_fmt_final = formatar_cep(cep)

                if not validar_cnpj_algoritmo(cnpj_limpo):
                    st.error("CNPJ inválido. Verifique os 14 dígitos.")
                elif cpf_responsavel.strip() and len(cpf_limpo) != 11:
                    st.error("CPF do Responsável inválido. Informe os 11 dígitos no formato 000.000.000-00.")
                elif not razao_social.strip() or not responsavel_pf.strip():
                    st.error("Preencha os campos obrigatórios: Razão Social e Responsável.")
                else:
                    try:
                        conn = conectar_db()
                        _garantir_coluna_observacoes(conn)
                        conn.execute(
                            """
                            INSERT INTO clientes (
                                cnpj, razao_social, nome_fantasia, responsavel_pf,
                                cpf_responsavel, telefone, email, cep, logradouro,
                                numero, complemento, bairro, cidade, uf,
                                categoria, status_cliente, cnae_principal, cnaes_secundarios,
                                etapa_funil, valor_estimado, servico_interesse,
                                proximo_contato, observacoes
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                cnpj_fmt_final,
                                razao_social.strip()[:160],
                                (nome_fantasia or razao_social).strip()[:140],
                                responsavel_pf.strip()[:100],
                                cpf_fmt_final,
                                telefone_fmt_final[:16],
                                email.strip()[:120],
                                cep_fmt_final[:9],
                                logradouro.strip()[:160],
                                numero.strip()[:20],
                                complemento.strip()[:100],
                                bairro.strip()[:100],
                                cidade.strip()[:100],
                                uf.strip().upper()[:2],
                                categoria,
                                status_cliente,
                                cnae_principal.strip()[:220],
                                cnaes_secundarios.strip()[:1000],
                                etapa_funil,
                                float(valor_estimado or 0.0),
                                servico_interesse,
                                proximo_contato_dt.strftime("%d/%m/%Y") if proximo_contato_dt else "",
                                observacoes.strip()[:1000],
                            ),
                        )
                        conn.commit()
                        conn.close()
                        _limpar_campos_cadastro_cliente()
                        st.session_state.msg_sucesso_cliente = (
                            f"✅ Cliente '{razao_social.strip()}' cadastrado com sucesso!"
                        )
                        st.rerun()
                    except ERROS_INTEGRIDADE:
                        st.error("Já existe um cliente cadastrado com este CNPJ.")

    st.divider()
    st.subheader("📋 Base de Clientes")
    if pode_editar:
        st.caption("Clique na caixa de seleção à esquerda de um cliente na listagem para abrir a tela de edição/exclusão.")

    f1, f2, f3 = st.columns([2.2, 1.3, 1.3])
    with f1:
        busca = st.text_input(
            _label_com_limite("Buscar por Razão Social, CNPJ ou Responsável", 120),
            max_chars=120,
            key="filtro_cli_busca",
        )
    with f2:
        filtro_cat = st.selectbox("Filtrar Categoria", ["Todas"] + CATEGORIAS_CLIENTE, key="filtro_cli_cat")
    with f3:
        filtro_status = st.selectbox("Filtrar Status", ["Todos"] + STATUS_CLIENTE, key="filtro_cli_status")

    conn = conectar_db()
    _garantir_coluna_observacoes(conn)
    df_clientes = pd.read_sql_query("SELECT * FROM clientes ORDER BY id DESC", conn)
    conn.close()

    if df_clientes.empty:
        st.info("Nenhum cliente cadastrado até o momento.")
        return

    df_filtrado = df_clientes.copy()
    if busca and busca.strip():
        termo = busca.strip().lower()
        termo_num = limpar_numeros(busca)
        mascara = (
            df_filtrado["razao_social"].fillna("").str.lower().str.contains(termo, regex=False)
            | df_filtrado["nome_fantasia"].fillna("").str.lower().str.contains(termo, regex=False)
            | df_filtrado["responsavel_pf"].fillna("").str.lower().str.contains(termo, regex=False)
            | df_filtrado["cnpj"].fillna("").str.lower().str.contains(termo, regex=False)
        )
        if termo_num:
            mascara = mascara | df_filtrado["cnpj"].fillna("").apply(limpar_numeros).str.contains(termo_num, regex=False)
        df_filtrado = df_filtrado[mascara]

    if filtro_cat != "Todas" and "categoria" in df_filtrado.columns:
        df_filtrado = df_filtrado[df_filtrado["categoria"] == filtro_cat]

    if filtro_status != "Todos" and "status_cliente" in df_filtrado.columns:
        df_filtrado = df_filtrado[df_filtrado["status_cliente"] == filtro_status]

    if df_filtrado.empty:
        st.warning("Nenhum cliente encontrado com os filtros aplicados.")
        return

    df_exibicao = df_filtrado.copy()
    df_exibicao["CNPJ"] = df_exibicao["cnpj"].apply(formatar_cnpj)
    df_exibicao["Telefone"] = df_exibicao["telefone"].apply(formatar_telefone)
    df_exibicao["Valor Estimado"] = df_exibicao["valor_estimado"].apply(formatar_moeda)
    df_exibicao["Follow-up"] = df_exibicao["proximo_contato"].apply(lambda d: avaliar_status_followup(d)[1])

    colunas_tab = [
        "id",
        "CNPJ",
        "razao_social",
        "responsavel_pf",
        "Telefone",
        "categoria",
        "status_cliente",
        "etapa_funil",
        "Valor Estimado",
        "Follow-up",
        "observacoes",
    ]
    colunas_existentes = [c for c in colunas_tab if c in df_exibicao.columns]

    df_tabela_pronta = df_exibicao[colunas_existentes].rename(
        columns={
            "id": "ID",
            "razao_social": "Razão Social",
            "responsavel_pf": "Responsável",
            "categoria": "Categoria",
            "status_cliente": "Status",
            "etapa_funil": "Etapa do Funil",
            "observacoes": "Observações",
        }
    )

    evento = st.dataframe(
        df_tabela_pronta,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="tabela_clientes_selecao",
        alt="Listagem de clientes cadastrados",
    )
    linhas_sel = getattr(getattr(evento, "selection", None), "rows", []) or []
    if linhas_sel and pode_editar:
        idx_linha = linhas_sel[0]
        if 0 <= idx_linha < len(df_filtrado):
            cid_escolhido = int(df_filtrado.iloc[idx_linha]["id"])
            _limpar_estado_prefixo(f"edcli_{cid_escolhido}")
            st.session_state["cli_editar_id_ativo"] = cid_escolhido
            st.rerun()
