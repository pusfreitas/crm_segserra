from datetime import date
import pandas as pd
import streamlit as st
from database import conectar_db, obter_permissoes_perfil
from utils import formatar_cnpj, formatar_moeda, avaliar_status_followup


def _navegar_para_tela(nome_tela):
    """Redireciona para outra tela do CRM respeitando as permissões do perfil logado."""
    perfil_atual = st.session_state.get("perfil_usuario", "Comercial / Atendimento")
    perms = obter_permissoes_perfil(perfil_atual)
    telas_autorizadas = perms.get("telas") or []
    if nome_tela not in telas_autorizadas:
        st.warning(f"Seu perfil ({perfil_atual}) não possui acesso à tela '{nome_tela}'.")
        return
    st.session_state["navegar_para_pendente"] = nome_tela
    st.rerun()


def renderizar_tela_dashboard():
    st.title("📊 Dashboard Executivo — SegSerra SST")
    nome_usr = st.session_state.get("nome_usuario") or st.session_state.get("usuario_atual") or "Equipe"
    perfil_atual = st.session_state.get("perfil_usuario", "Comercial / Atendimento")
    perms = obter_permissoes_perfil(perfil_atual)
    telas_autorizadas = perms.get("telas") or []
    pode_editar = bool(perms.get("pode_editar", True))

    pode_ver_propostas = "Emissão de Propostas" in telas_autorizadas
    pode_ver_clientes = "Clientes (Consulta e Cadastro)" in telas_autorizadas
    pode_ver_agenda = "Agenda & Follow-ups" in telas_autorizadas
    pode_ver_checklist = "Checklist Visita Técnica" in telas_autorizadas

    st.caption(
        f"Bem-vindo(a), **{nome_usr}** — Resumo operacional e comercial de hoje ({date.today().strftime('%d/%m/%Y')})."
    )

    conn = conectar_db()
    df_clientes = pd.read_sql_query("SELECT * FROM clientes", conn)
    df_propostas = (
        pd.read_sql_query(
            """
            SELECT p.*, c.razao_social, c.cnpj
            FROM propostas p
            LEFT JOIN clientes c ON c.id = p.cliente_id
            ORDER BY p.id DESC
            """,
            conn,
        )
        if pode_ver_propostas
        else pd.DataFrame()
    )
    df_checklists = (
        pd.read_sql_query(
            """
            SELECT ch.id, ch.data_visita, c.razao_social, ch.responsavel_tecnico, ch.qtd_nao
            FROM checklists_visita ch
            LEFT JOIN clientes c ON c.id = ch.cliente_id
            ORDER BY ch.id DESC
            LIMIT 20
            """,
            conn,
        )
        if pode_ver_checklist and not pode_ver_propostas
        else pd.DataFrame()
    )
    conn.close()

    # Métricas de Propostas em Aberto (somente perfis com acesso a propostas)
    if pode_ver_propostas and not df_propostas.empty and "status_proposta" in df_propostas.columns:
        df_abertas = df_propostas[
            df_propostas["status_proposta"].fillna("Aguardando Aceite") == "Aguardando Aceite"
        ].copy()
    else:
        df_abertas = df_propostas.copy()

    qtd_prop_abertas = len(df_abertas)
    valor_prop_aberto = float(df_abertas["valor_investimento"].fillna(0.0).sum()) if not df_abertas.empty else 0.0

    # Métricas de Follow-ups (Vencidos / Hoje)
    followups_vencidos = []
    followups_hoje = []
    if not df_clientes.empty:
        for _, row in df_clientes.iterrows():
            status_cli = str(row.get("status_cliente") or "Ativo")
            if status_cli == "Inativo":
                continue
            prox = str(row.get("proximo_contato") or "").strip()
            cod_st, desc_st = avaliar_status_followup(prox)
            item_fu = {
                "id": int(row["id"]),
                "razao_social": row.get("razao_social") or "",
                "cnpj": formatar_cnpj(row.get("cnpj") or ""),
                "responsavel": row.get("responsavel_pf") or "",
                "telefone": row.get("telefone") or "",
                "proximo_contato": prox,
                "status_label": desc_st,
                "etapa_funil": row.get("etapa_funil") or "",
            }
            if cod_st == "ATRASADO":
                followups_vencidos.append(item_fu)
            elif cod_st == "HOJE":
                followups_hoje.append(item_fu)

    if pode_ver_propostas:
        m1, m2, m3, m4 = st.columns(4)
        with m1:
            st.metric("📄 Propostas em Aberto", f"{qtd_prop_abertas}")
        with m2:
            st.metric("💰 Valor em Aberto", formatar_moeda(valor_prop_aberto))
        with m3:
            st.metric("🔴 Follow-ups Vencidos", f"{len(followups_vencidos)}")
        with m4:
            st.metric("🟡 Follow-ups para Hoje", f"{len(followups_hoje)}")
    else:
        m1, m2, m3 = st.columns(3)
        with m1:
            st.metric("🔴 Follow-ups Vencidos", f"{len(followups_vencidos)}")
        with m2:
            st.metric("🟡 Follow-ups para Hoje", f"{len(followups_hoje)}")
        with m3:
            st.metric("📋 Checklists Recentes", f"{len(df_checklists)}")

    st.divider()

    # Atalhos rápidos apenas para telas autorizadas
    atalhos = []
    if pode_ver_clientes:
        atalhos.append(("🏢 Consultar / Cadastrar Clientes", "Clientes (Consulta e Cadastro)", "dash_btn_clientes"))
    if pode_ver_propostas:
        atalhos.append(("📑 Ir para Emissão de Propostas", "Emissão de Propostas", "dash_btn_propostas"))
    if pode_ver_agenda:
        atalhos.append(("📅 Abrir Agenda Completa", "Agenda & Follow-ups", "dash_btn_agenda"))
    if pode_ver_checklist:
        atalhos.append(("📋 Ir para Checklist Visita Técnica", "Checklist Visita Técnica", "dash_btn_checklist"))

    if atalhos:
        cols_atalhos = st.columns(len(atalhos))
        for col_a, (lbl_a, dest_a, key_a) in zip(cols_atalhos, atalhos):
            with col_a:
                if st.button(lbl_a, width="stretch", key=key_a):
                    _navegar_para_tela(dest_a)

    st.divider()

    col_esq, col_dir = st.columns([1.2, 1.2])

    with col_esq:
        if pode_ver_propostas:
            st.subheader("📑 Propostas em Aberto")
            if df_abertas.empty:
                st.info("Nenhuma proposta aguardando aceite no momento.")
            else:
                st.caption("Clique na caixa de seleção à esquerda de uma proposta para abri-la diretamente.")
                df_abertas = df_abertas.reset_index(drop=True)
                df_abertas_view = df_abertas.copy()
                df_abertas_view["Valor"] = df_abertas_view["valor_investimento"].apply(formatar_moeda)
                ev_prop = st.dataframe(
                    df_abertas_view[["id", "data_emissao", "razao_social", "Valor"]].rename(
                        columns={
                            "id": "ID",
                            "data_emissao": "Emissão",
                            "razao_social": "Cliente",
                        }
                    ),
                    width="stretch",
                    hide_index=True,
                    on_select="rerun",
                    selection_mode="single-row",
                    key="dash_tabela_propostas",
                    alt="Propostas em aberto aguardando aceite",
                )
                linhas_p = getattr(getattr(ev_prop, "selection", None), "rows", []) or []
                if linhas_p:
                    idx_p = linhas_p[0]
                    if 0 <= idx_p < len(df_abertas):
                        st.session_state["proposta_pre_selecionada_id"] = int(df_abertas.iloc[idx_p]["id"])
                        _navegar_para_tela("Emissão de Propostas")
        else:
            st.subheader("📋 Últimos Checklists de Visita Técnica")
            if df_checklists.empty:
                st.info("Nenhum checklist de visita técnica emitido até o momento.")
            else:
                st.dataframe(
                    df_checklists.rename(
                        columns={
                            "id": "ID",
                            "data_visita": "Data",
                            "razao_social": "Cliente",
                            "responsavel_tecnico": "Responsável Técnico",
                            "qtd_nao": "Pendências",
                        }
                    ),
                    width="stretch",
                    hide_index=True,
                    alt="Últimos checklists de visita técnica emitidos",
                )

    with col_dir:
        st.subheader("⏰ Follow-ups Vencidos ou para Hoje")
        lista_alertas = followups_vencidos + followups_hoje
        if not lista_alertas:
            st.success("Nenhum follow-up atrasado ou vencendo hoje!")
        else:
            if pode_ver_clientes and pode_editar:
                st.caption("Clique na caixa de seleção à esquerda de um cliente para abrir seu cadastro.")
            elif pode_ver_agenda:
                st.caption("Clique na caixa de seleção à esquerda de um item para abrir a agenda.")
            df_fu = pd.DataFrame(lista_alertas).reset_index(drop=True)
            ev_fu = st.dataframe(
                df_fu[["razao_social", "responsavel", "telefone", "status_label"]].rename(
                    columns={
                        "razao_social": "Cliente",
                        "responsavel": "Responsável",
                        "telefone": "Telefone",
                        "status_label": "Situação",
                    }
                ),
                width="stretch",
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
                key="dash_tabela_followups",
                alt="Follow-ups vencidos ou agendados para hoje",
            )
            linhas_f = getattr(getattr(ev_fu, "selection", None), "rows", []) or []
            if linhas_f:
                idx_f = linhas_f[0]
                if 0 <= idx_f < len(df_fu):
                    if pode_ver_clientes and pode_editar:
                        st.session_state["cli_editar_id_ativo"] = int(df_fu.iloc[idx_f]["id"])
                        _navegar_para_tela("Clientes (Consulta e Cadastro)")
                    elif pode_ver_agenda:
                        _navegar_para_tela("Agenda & Follow-ups")
