import os
import html
import logging
import streamlit as st
from database import inicializar_db, obter_permissoes_usuario, salvar_preferencia_menu_fixo
from utils import (
    aplicar_identidade_visual,
    controlar_auto_ocultar_menu_lateral,
    renderizar_logo_segserra,
)
from tela_login import (
    renderizar_tela_login,
    renderizar_troca_senha_obrigatoria,
    realizar_logout,
    renderizar_gestao_usuarios,
)
from tela_dashboard import renderizar_tela_dashboard
from tela_clientes import renderizar_tela_clientes
from tela_servicos import renderizar_tela_servicos
from tela_funil import renderizar_tela_funil
from tela_atividades import renderizar_tela_atividades
from tela_agenda import renderizar_tela_agenda, renderizar_alerta_dia_topo
from tela_propostas import renderizar_tela_propostas, renderizar_aceite_cliente_por_token
from tela_checklist import renderizar_tela_checklist

ORDEM_MENU = [
    "Dashboard",
    "Clientes (Consulta e Cadastro)",
    "Catálogo de Serviços",
    "Funil de Vendas (Pipeline)",
    "Lançar Atividades",
    "Agenda & Follow-ups",
    "Emissão de Propostas",
    "Checklist Visita Técnica",
    "Usuários e Senhas",
]

MENU_VISUAL = {
    "Dashboard": ("Dashboard", ":material/dashboard:"),
    "Clientes (Consulta e Cadastro)": ("Clientes", ":material/business:"),
    "Catálogo de Serviços": ("Catálogo de Serviços", ":material/inventory_2:"),
    "Funil de Vendas (Pipeline)": ("Funil de Vendas", ":material/filter_alt:"),
    "Lançar Atividades": ("Atividades", ":material/assignment:"),
    "Agenda & Follow-ups": ("Agenda & Follow-ups", ":material/calendar_month:"),
    "Emissão de Propostas": ("Propostas", ":material/description:"),
    "Checklist Visita Técnica": ("Checklist Visita Técnica", ":material/fact_check:"),
    "Usuários e Senhas": ("Usuários e Senhas", ":material/manage_accounts:"),
}


def _selecionar_pagina_sidebar(destino):
    st.session_state.pagina_ativa = destino
    if not st.session_state.get("menu_fixo", False):
        st.session_state["_sync_sidebar_seq"] = int(st.session_state.get("_sync_sidebar_seq", 0)) + 1

st.set_page_config(
    page_title="SegSerra CRM - Gestão Comercial e SST",
    page_icon="➕",
    layout="wide",
    initial_sidebar_state="expanded" if st.session_state.get("menu_fixo", False) else "collapsed",
)

try:
    inicializar_db()

    token_proposta_url = st.query_params.get("proposta")
    if token_proposta_url:
        renderizar_aceite_cliente_por_token(token_proposta_url)
    else:
        if "menu_fixo" not in st.session_state:
            st.session_state.menu_fixo = False

        aplicar_identidade_visual(menu_fixo=st.session_state.menu_fixo)

        if "logado" not in st.session_state:
            st.session_state.logado = False

        if "usuario_atual" not in st.session_state:
            st.session_state.usuario_atual = None

        if not st.session_state.logado:
            renderizar_tela_login()
        elif st.session_state.get("precisa_trocar_senha"):
            renderizar_troca_senha_obrigatoria()
        else:
            perfil_atual = st.session_state.get("perfil_usuario") or "Comercial / Atendimento"
            perms = obter_permissoes_usuario(
                usuario_id=st.session_state.get("usuario_id"),
                usuario_login=st.session_state.get("usuario_atual"),
                perfil=perfil_atual,
            )
            telas_autorizadas = [t for t in ORDEM_MENU if t in (perms.get("telas") or [])]

            # Garante que Dashboard apareça no menu mesmo se o registro antigo do perfil no banco não o listava
            if "Dashboard" not in telas_autorizadas:
                telas_autorizadas.insert(0, "Dashboard")

            # Aplica redirecionamento pendente antes de instanciar o st.radio
            destino_pendente = st.session_state.get("navegar_para_pendente")
            if destino_pendente:
                st.session_state.navegar_para_pendente = None
                if destino_pendente in telas_autorizadas:
                    st.session_state.pagina_ativa = destino_pendente

            if "pagina_ativa" not in st.session_state or st.session_state.pagina_ativa not in telas_autorizadas:
                st.session_state.pagina_ativa = "Dashboard"

            pagina = st.session_state.pagina_ativa

            with st.sidebar:
                renderizar_logo_segserra(centralizado=True, tema_escuro=True)

                telas_principais = [t for t in telas_autorizadas if t != "Usuários e Senhas"]
                telas_admin = [t for t in telas_autorizadas if t == "Usuários e Senhas"]

                st.html(
                    """
                    <div style="border-top:1px solid rgba(45,210,205,0.22);margin:6px 0 6px 0;"></div>
                    <div style="font-size:10.5px;font-weight:700;letter-spacing:1.2px;
                                color:#7dd3fc;opacity:0.85;text-transform:uppercase;
                                padding:2px 6px 0 6px;">
                        Navegação
                    </div>
                    """
                )

                with st.container(key="nav_menu_crm", gap="xxsmall"):
                    for idx_m, tela_nome in enumerate(telas_principais):
                        rotulo, icone = MENU_VISUAL.get(tela_nome, (tela_nome, ":material/chevron_right:"))
                        ativo = pagina == tela_nome
                        st.button(
                            rotulo,
                            icon=icone,
                            type="primary" if ativo else "tertiary",
                            width="stretch",
                            key=f"nav_btn_{idx_m}",
                            on_click=_selecionar_pagina_sidebar,
                            args=(tela_nome,),
                        )

                    if telas_admin:
                        st.html(
                            """
                            <div style="font-size:10.5px;font-weight:700;letter-spacing:1.2px;
                                        color:#7dd3fc;opacity:0.85;text-transform:uppercase;
                                        padding:8px 6px 2px 6px;">
                                Administração
                            </div>
                            """
                        )
                        for idx_a, tela_nome in enumerate(telas_admin):
                            rotulo, icone = MENU_VISUAL.get(tela_nome, (tela_nome, ":material/manage_accounts:"))
                            ativo = pagina == tela_nome
                            st.button(
                                rotulo,
                                icon=icone,
                                type="primary" if ativo else "tertiary",
                                width="stretch",
                                key=f"nav_adm_btn_{idx_a}",
                                on_click=_selecionar_pagina_sidebar,
                                args=(tela_nome,),
                            )

                st.html('<div style="border-top:1px solid rgba(45,210,205,0.22);margin:8px 0 4px 0;"></div>')

                with st.container(key="sidebar_footer_crm", gap="xsmall"):
                    menu_fixo_ativo = st.toggle(
                        "Fixar menu lateral",
                        value=st.session_state.menu_fixo,
                        key="chk_menu_fixo",
                    )
                    if menu_fixo_ativo != st.session_state.menu_fixo:
                        st.session_state.menu_fixo = menu_fixo_ativo
                        salvar_preferencia_menu_fixo(st.session_state.get("usuario_id"), menu_fixo_ativo)
                        st.session_state["_sync_sidebar_seq"] = int(
                            st.session_state.get("_sync_sidebar_seq", 0)
                        ) + 1
                        st.rerun()

                    if st.session_state.usuario_atual:
                        nome_exib = str(st.session_state.get("nome_usuario") or st.session_state.usuario_atual)
                        inicial = nome_exib.strip()[:1].upper() or "U"
                        login_exib = str(st.session_state.usuario_atual)
                        st.html(
                            f"""
                            <div style="display:flex;align-items:center;gap:10px;
                                        background:rgba(255,255,255,0.06);
                                        border:1px solid rgba(45,210,205,0.22);
                                        border-radius:10px;padding:9px 11px;">
                                <div style="width:32px;height:32px;border-radius:999px;flex-shrink:0;
                                            background:linear-gradient(135deg,#2dd2cd,#149e99);
                                            color:#063236;font-weight:700;font-size:14px;
                                            display:flex;align-items:center;justify-content:center;">
                                    {html.escape(inicial)}
                                </div>
                                <div style="min-width:0;line-height:1.3;">
                                    <div style="font-size:13px;font-weight:600;color:#f8fafc;
                                                white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                                        {html.escape(nome_exib)}
                                    </div>
                                    <div style="font-size:11px;color:#99f6e4;opacity:0.9;
                                                white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                                        {html.escape(login_exib)} · {html.escape(perfil_atual)}
                                    </div>
                                </div>
                            </div>
                            """
                        )

                    st.button(
                        "Sair do sistema",
                        icon=":material/logout:",
                        on_click=realizar_logout,
                        width="stretch",
                        key="btn_sair_crm",
                    )
                    st.html(
                        """
                        <div style="text-align:center;font-size:11px;color:#94a3b8;padding-top:2px;">
                            SegSerra · Bento Gonçalves/RS
                        </div>
                        """
                    )

            if st.session_state.get("_pagina_anterior") != pagina:
                if pagina == "Emissão de Propostas" and st.session_state.get("proposta_pre_selecionada_id") is None:
                    st.session_state["prop_modo"] = "lista"
                    st.session_state["prop_editar_id_ativo"] = None
                elif pagina == "Lançar Atividades" and st.session_state.get("cliente_pre_selecionado_id") is None:
                    st.session_state["ativ_modo"] = "lista"
                    st.session_state["ativ_editar_id_ativo"] = None
                elif pagina == "Checklist Visita Técnica":
                    st.session_state["chk_modo"] = "lista"
                    st.session_state["chk_editar_id_ativo"] = None
                elif pagina == "Catálogo de Serviços":
                    st.session_state["filtro_situacao_servicos"] = "Ativos"
                st.session_state["_pagina_anterior"] = pagina

            if pagina not in (
                "Dashboard",
                "Clientes (Consulta e Cadastro)",
                "Catálogo de Serviços",
                "Agenda & Follow-ups",
                "Emissão de Propostas",
                "Checklist Visita Técnica",
                "Usuários e Senhas",
            ):
                renderizar_alerta_dia_topo()

            pode_ed = bool(perms.get("pode_editar", True))
            pode_ex = bool(perms.get("pode_excluir", False))

            if pagina not in telas_autorizadas:
                st.error("Acesso bloqueado: seu perfil não tem permissão para acessar esta tela.")
            elif pagina == "Dashboard":
                renderizar_tela_dashboard()
            elif pagina == "Clientes (Consulta e Cadastro)":
                renderizar_tela_clientes(pode_editar=pode_ed, pode_excluir=pode_ex)
            elif pagina == "Catálogo de Serviços":
                renderizar_tela_servicos(pode_editar=pode_ed, pode_excluir=pode_ex)
            elif pagina == "Funil de Vendas (Pipeline)":
                renderizar_tela_funil()
            elif pagina == "Lançar Atividades":
                renderizar_tela_atividades(pode_editar=pode_ed, pode_excluir=pode_ex)
            elif pagina == "Agenda & Follow-ups":
                renderizar_tela_agenda()
            elif pagina == "Emissão de Propostas":
                renderizar_tela_propostas(pode_editar=pode_ed, pode_excluir=pode_ex)
            elif pagina == "Checklist Visita Técnica":
                renderizar_tela_checklist(pode_editar=pode_ed, pode_excluir=pode_ex)
            elif pagina == "Usuários e Senhas":
                renderizar_gestao_usuarios()

            controlar_auto_ocultar_menu_lateral(
                menu_fixo=st.session_state.menu_fixo,
                sync_seq=st.session_state.get("_sync_sidebar_seq", 0),
            )

except Exception as e:
    logging.exception("Erro inesperado ao carregar o CRM SegSerra")
    st.error("Ocorreu um erro interno ao carregar o sistema. Tente atualizar a página ou contate o administrador.")
    if os.environ.get("CRM_DEBUG") == "1":
        st.exception(e)
