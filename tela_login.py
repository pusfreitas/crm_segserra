import json
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st
from database import (
    conectar_db,
    gerar_hash_senha,
    verificar_senha,
    hash_senha_eh_legado,
    validar_forca_senha,
    obter_permissoes_perfil,
    ERROS_INTEGRIDADE,
)
from utils import renderizar_logo_segserra

TODAS_TELAS_SISTEMA = [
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

PERFIS_PADRAO = [
    "Administrador",
    "Comercial / Atendimento",
    "Técnico SST",
]

MAX_TENTATIVAS_LOGIN = 5
BLOQUEIO_LOGIN_MINUTOS = 5


def _garantir_tabela_tentativas(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS login_tentativas (
            usuario TEXT PRIMARY KEY,
            tentativas INTEGER DEFAULT 0,
            bloqueado_ate TEXT DEFAULT ''
        )
        """
    )


def _verificar_bloqueio_login(conn, usuario_login):
    _garantir_tabela_tentativas(conn)
    row = conn.execute(
        "SELECT tentativas, bloqueado_ate FROM login_tentativas WHERE usuario = ?",
        (usuario_login,),
    ).fetchone()
    if not row:
        return False, 0
    _, bloq_str = row
    if not bloq_str:
        return False, 0
    try:
        bloq_dt = datetime.fromisoformat(str(bloq_str))
    except Exception:
        return False, 0
    agora = datetime.now()
    if bloq_dt > agora:
        segundos = int((bloq_dt - agora).total_seconds())
        minutos = max(1, (segundos + 59) // 60)
        return True, minutos
    return False, 0


def _registrar_falha_login(conn, usuario_login):
    _garantir_tabela_tentativas(conn)
    row = conn.execute(
        "SELECT tentativas FROM login_tentativas WHERE usuario = ?",
        (usuario_login,),
    ).fetchone()
    tentativas = (int(row[0]) if row else 0) + 1
    bloq_str = ""
    if tentativas >= MAX_TENTATIVAS_LOGIN:
        bloq_str = (datetime.now() + timedelta(minutes=BLOQUEIO_LOGIN_MINUTOS)).isoformat()
    conn.execute(
        """
        INSERT INTO login_tentativas (usuario, tentativas, bloqueado_ate)
        VALUES (?, ?, ?)
        ON CONFLICT(usuario) DO UPDATE SET
            tentativas = excluded.tentativas,
            bloqueado_ate = excluded.bloqueado_ate
        """,
        (usuario_login, tentativas, bloq_str),
    )
    conn.commit()
    return tentativas


def _limpar_tentativas_login(conn, usuario_login):
    _garantir_tabela_tentativas(conn)
    conn.execute("DELETE FROM login_tentativas WHERE usuario = ?", (usuario_login,))
    conn.commit()


def _salvar_permissoes_no_banco(perfil_alvo, telas_escolhidas, perm_editar, perm_excluir):
    if st.session_state.get("perfil_usuario") != "Administrador":
        raise PermissionError("Apenas administradores podem alterar permissões de perfis.")
    conn = conectar_db()
    conn.execute(
        """
        INSERT INTO permissoes_perfil (perfil, telas_json, pode_editar, pode_excluir)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(perfil) DO UPDATE SET
            telas_json = excluded.telas_json,
            pode_editar = excluded.pode_editar,
            pode_excluir = excluded.pode_excluir
        """,
        (
            perfil_alvo,
            json.dumps(telas_escolhidas, ensure_ascii=False),
            1 if perm_editar else 0,
            1 if perm_excluir else 0,
        ),
    )
    conn.commit()
    conn.close()


def renderizar_tela_login():
    col1, col2, col3 = st.columns([1, 1.15, 1])
    with col2:
        st.write("")
        st.write("")
        with st.container(border=True):
            renderizar_logo_segserra(centralizado=True, tema_escuro=False)
            st.markdown(
                "<h4 style='text-align: center; margin-top: 0; color: #334155;'>🔒 Portal CRM & Gestão Comercial</h4>",
                unsafe_allow_html=True,
            )
            st.caption("Informe suas credenciais individuais para acessar o sistema.")

            with st.form("form_login"):
                usuario_input = st.text_input("Usuário (Login)").strip().lower()
                senha_input = st.text_input("Senha", type="password")
                entrar = st.form_submit_button("Acessar Sistema", width="stretch", type="primary")

                if entrar:
                    if not usuario_input or not senha_input:
                        st.warning("Preencha o usuário e a senha.")
                    else:
                        conn = conectar_db()
                        bloqueado, mins_rest = _verificar_bloqueio_login(conn, usuario_input)
                        if bloqueado:
                            conn.close()
                            st.error(
                                f"🔒 Muitas tentativas incorretas. Aguarde aproximadamente {mins_rest} minuto(s) para tentar novamente."
                            )
                            return

                        cursor = conn.cursor()
                        cursor.execute(
                            """
                            SELECT id, usuario, nome_completo, senha_hash, perfil, ativo, precisa_trocar_senha
                            FROM usuarios
                            WHERE LOWER(usuario) = ?
                            """,
                            (usuario_input,),
                        )
                        user_row = cursor.fetchone()

                        if not user_row:
                            tent = _registrar_falha_login(conn, usuario_input)
                            conn.close()
                            if tent >= MAX_TENTATIVAS_LOGIN:
                                st.error(
                                    f"🔒 Muitas tentativas incorretas. Acesso temporariamente bloqueado por {BLOQUEIO_LOGIN_MINUTOS} minutos."
                                )
                            else:
                                st.error("Usuário ou senha incorretos!")
                        else:
                            uid, u_login, u_nome, u_hash, u_perfil, u_ativo, u_trocar = user_row
                            if not verificar_senha(senha_input, u_hash):
                                tent = _registrar_falha_login(conn, usuario_input)
                                conn.close()
                                if tent >= MAX_TENTATIVAS_LOGIN:
                                    st.error(
                                        f"🔒 Muitas tentativas incorretas. Acesso temporariamente bloqueado por {BLOQUEIO_LOGIN_MINUTOS} minutos."
                                    )
                                else:
                                    st.error("Usuário ou senha incorretos!")
                            elif int(u_ativo or 0) == 0:
                                conn.close()
                                st.error("🚫 Este usuário está inativo. Contate o Administrador.")
                            else:
                                _limpar_tentativas_login(conn, usuario_input)
                                # Migra automaticamente hashes SHA-256 antigos para PBKDF2-HMAC-SHA256
                                if hash_senha_eh_legado(u_hash):
                                    conn.execute(
                                        "UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                                        (gerar_hash_senha(senha_input), int(uid)),
                                    )
                                    conn.commit()
                                conn.close()

                                precisa_trocar = bool(u_trocar) or (u_login == "admin" and senha_input == "1234")
                                perms = obter_permissoes_perfil(u_perfil)
                                telas_permitidas = perms.get("telas") or ["Dashboard"]

                                st.session_state.logado = True
                                st.session_state.usuario_id = int(uid)
                                st.session_state.usuario_atual = u_login
                                st.session_state.nome_usuario = u_nome
                                st.session_state.perfil_usuario = u_perfil
                                st.session_state.precisa_trocar_senha = precisa_trocar
                                st.session_state.menu_fixo = False
                                st.session_state.pop("chk_menu_fixo", None)
                                st.session_state.pagina_ativa = (
                                    "Dashboard" if "Dashboard" in telas_permitidas else telas_permitidas[0]
                                )
                                st.rerun()


def renderizar_troca_senha_obrigatoria():
    col1, col2, col3 = st.columns([1, 1.25, 1])
    with col2:
        st.write("")
        with st.container(border=True):
            renderizar_logo_segserra(centralizado=True, tema_escuro=False)
            st.subheader("🔐 Troca Obrigatória de Senha")
            st.warning(
                "Por segurança, defina uma nova senha pessoal (mínimo de 8 caracteres com letras e números) "
                "antes de acessar o CRM."
            )
            with st.form("form_troca_obrigatoria", clear_on_submit=True):
                nova_senha = st.text_input("Nova Senha *", type="password")
                conf_senha = st.text_input("Confirmar Nova Senha *", type="password")
                c1, c2 = st.columns([1.6, 1.0])
                with c1:
                    btn_salvar = st.form_submit_button("💾 Definir Nova Senha", type="primary", width="stretch")
                with c2:
                    btn_sair = st.form_submit_button("Sair", width="stretch")

                if btn_sair:
                    realizar_logout()
                    st.rerun()

                if btn_salvar:
                    ok_forca, msg_forca = validar_forca_senha(nova_senha)
                    if not ok_forca:
                        st.error(msg_forca)
                    elif nova_senha == "1234":
                        st.error("Escolha uma senha diferente da senha padrão.")
                    elif nova_senha != conf_senha:
                        st.error("A confirmação de senha não confere.")
                    else:
                        conn = conectar_db()
                        conn.execute(
                            "UPDATE usuarios SET senha_hash = ?, precisa_trocar_senha = 0 WHERE id = ?",
                            (gerar_hash_senha(nova_senha), int(st.session_state.usuario_id)),
                        )
                        conn.commit()
                        conn.close()
                        st.session_state.precisa_trocar_senha = False
                        st.success("✅ Senha atualizada com sucesso!")
                        st.rerun()


def realizar_logout():
    for chave in [
        "logado",
        "usuario_id",
        "usuario_atual",
        "nome_usuario",
        "perfil_usuario",
        "pagina_ativa",
        "precisa_trocar_senha",
    ]:
        st.session_state[chave] = False if chave in ("logado", "precisa_trocar_senha") else None


def renderizar_gestao_usuarios():
    st.title("👥 Usuários e Permissões")

    perfil_logado = st.session_state.get("perfil_usuario", "Comercial / Atendimento")
    perms_logado = obter_permissoes_perfil(perfil_logado)
    pode_editar = perms_logado.get("pode_editar", False)

    if perfil_logado == "Administrador":
        aba_equipe, aba_permissoes, aba_minha_senha = st.tabs(
            [
                "👥 Cadastrar e Gerenciar Equipe",
                "🛡️ Permissões por Perfil",
                "🔑 Alterar Minha Senha",
            ]
        )
    else:
        aba_equipe = None
        aba_permissoes = None
        aba_minha_senha = st.container()

    # --- ABA 1: CADASTRAR E GERENCIAR EQUIPE ---
    if aba_equipe is not None:
        with aba_equipe:
            c_novo, c_editar = st.columns([1.1, 1.3])

            with c_novo:
                st.subheader("➕ Cadastrar Novo Usuário")
                with st.form("form_novo_usuario", clear_on_submit=True):
                    novo_nome = st.text_input("Nome Completo do Colaborador *", placeholder="Ex: João Silva")
                    novo_login = st.text_input("Login de Acesso (sem espaços) *", placeholder="Ex: joao.silva")
                    nova_senha = st.text_input("Senha Inicial (mín. 8 caracteres, letras e números) *", type="password")
                    novo_perfil = st.selectbox("Perfil de Acesso *", PERFIS_PADRAO)
                    exigir_troca = st.checkbox("Exigir troca de senha no primeiro login", value=True)

                    btn_criar = st.form_submit_button("💾 Criar Usuário", width="stretch", type="primary")
                    if btn_criar:
                        login_limpo = novo_login.strip().lower().replace(" ", "")
                        ok_forca, msg_forca = validar_forca_senha(nova_senha)
                        if not novo_nome.strip() or not login_limpo:
                            st.error("Preencha o Nome e o Login de Acesso.")
                        elif not ok_forca:
                            st.error(msg_forca)
                        else:
                            try:
                                conn = conectar_db()
                                conn.execute(
                                    """
                                    INSERT INTO usuarios (usuario, nome_completo, senha_hash, perfil, ativo, precisa_trocar_senha)
                                    VALUES (?, ?, ?, ?, 1, ?)
                                    """,
                                    (
                                        login_limpo,
                                        novo_nome.strip(),
                                        gerar_hash_senha(nova_senha),
                                        novo_perfil,
                                        1 if exigir_troca else 0,
                                    ),
                                )
                                conn.commit()
                                conn.close()
                                st.success(f"✅ Usuário '{login_limpo}' criado com sucesso!")
                                st.rerun()
                            except ERROS_INTEGRIDADE:
                                st.error("Este login de usuário já existe no sistema!")

            with c_editar:
                st.subheader("⚙️ Editar / Redefinir Senha / Bloquear")
                conn = conectar_db()
                df_users = pd.read_sql_query(
                    """
                    SELECT id, usuario, nome_completo, perfil, ativo
                    FROM usuarios
                    ORDER BY id ASC
                    """,
                    conn,
                )
                conn.close()

                if not df_users.empty:
                    opcoes_u = {
                        f"{r['nome_completo']} ({r['usuario']}) - {'🟢 Ativo' if r['ativo'] else '🔴 Inativo'}": r
                        for _, r in df_users.iterrows()
                    }
                    user_sel_lbl = st.selectbox("Selecione o usuário:", list(opcoes_u.keys()), key="sel_edit_usuario_lbl")
                    u_sel = opcoes_u[user_sel_lbl]
                    uid_sel = int(u_sel["id"])

                    perfis_lista = list(PERFIS_PADRAO)
                    if u_sel["perfil"] not in perfis_lista:
                        perfis_lista.append(u_sel["perfil"])
                    idx_p = perfis_lista.index(u_sel["perfil"])

                    with st.form(f"form_edit_user_{uid_sel}"):
                        ed_nome = st.text_input("Nome Completo", value=u_sel["nome_completo"])
                        ed_perfil = st.selectbox("Perfil", perfis_lista, index=idx_p)
                        ed_nova_senha = st.text_input("Nova Senha (deixe em branco para manter)", type="password")
                        ed_exigir_troca = st.checkbox("Exigir troca de senha ao redefinir", value=True)
                        ed_ativo = st.checkbox("Usuário Ativo (Permitir Login)", value=bool(u_sel["ativo"]))

                        c_b1, c_b2 = st.columns(2)
                        with c_b1:
                            btn_upd = st.form_submit_button("💾 Salvar Alterações", width="stretch", type="primary")
                        with c_b2:
                            btn_del = st.form_submit_button("🗑️ Excluir Usuário", width="stretch")

                        if btn_upd:
                            if uid_sel == st.session_state.get("usuario_id") and not ed_ativo:
                                st.error("Você não pode desativar o seu próprio usuário logado!")
                            elif ed_nova_senha.strip():
                                ok_forca, msg_forca = validar_forca_senha(ed_nova_senha.strip())
                                if not ok_forca:
                                    st.error(msg_forca)
                                else:
                                    conn = conectar_db()
                                    conn.execute(
                                        """
                                        UPDATE usuarios
                                        SET nome_completo = ?, perfil = ?, ativo = ?, senha_hash = ?, precisa_trocar_senha = ?
                                        WHERE id = ?
                                        """,
                                        (
                                            ed_nome.strip(),
                                            ed_perfil,
                                            int(ed_ativo),
                                            gerar_hash_senha(ed_nova_senha.strip()),
                                            1 if ed_exigir_troca else 0,
                                            uid_sel,
                                        ),
                                    )
                                    _limpar_tentativas_login(conn, str(u_sel["usuario"]).lower())
                                    conn.commit()
                                    conn.close()
                                    st.success("✅ Usuário e senha atualizados com sucesso!")
                                    st.rerun()
                            else:
                                conn = conectar_db()
                                conn.execute(
                                    "UPDATE usuarios SET nome_completo = ?, perfil = ?, ativo = ? WHERE id = ?",
                                    (ed_nome.strip(), ed_perfil, int(ed_ativo), uid_sel),
                                )
                                conn.commit()
                                conn.close()
                                st.success("✅ Usuário atualizado com sucesso!")
                                st.rerun()

                        if btn_del:
                            if uid_sel == st.session_state.get("usuario_id"):
                                st.error("Você não pode excluir o seu próprio usuário enquanto estiver logado!")
                            elif u_sel["usuario"] == "admin":
                                st.error("O usuário 'admin' principal não pode ser excluído.")
                            else:
                                conn = conectar_db()
                                conn.execute("DELETE FROM usuarios WHERE id = ?", (uid_sel,))
                                conn.commit()
                                conn.close()
                                st.success("🗑️ Usuário excluído com sucesso!")
                                st.rerun()

            st.divider()
            st.subheader("📋 Lista de Usuários Cadastrados")
            conn = conectar_db()
            df_exib = pd.read_sql_query(
                """
                SELECT id, usuario, nome_completo, perfil, ativo
                FROM usuarios
                ORDER BY id ASC
                """,
                conn,
            )
            conn.close()
            if not df_exib.empty:
                df_exib["Status"] = df_exib["ativo"].apply(lambda x: "🟢 Ativo" if x == 1 else "🔴 Inativo")
                df_exib = df_exib.rename(
                    columns={
                        "id": "ID",
                        "usuario": "Login",
                        "nome_completo": "Nome Completo",
                        "perfil": "Perfil de Acesso",
                    }
                )[["ID", "Nome Completo", "Login", "Perfil de Acesso", "Status"]]
                st.dataframe(df_exib, width="stretch", hide_index=True, alt="Lista de usuários cadastrados")

    # --- ABA 2: PERMISSÕES POR PERFIL ---
    if aba_permissoes is not None:
        with aba_permissoes:
            st.subheader("🛡️ Permissões por Perfil de Acesso")
            perfil_alvo = st.selectbox("Selecione o perfil para configurar:", PERFIS_PADRAO, key="sel_perfil_perm")
            perms_atuais = obter_permissoes_perfil(perfil_alvo)

            telas_marcas_padrao = [t for t in (perms_atuais.get("telas") or []) if t in TODAS_TELAS_SISTEMA]
            with st.form(f"form_perm_{perfil_alvo}"):
                telas_escolhidas = st.multiselect(
                    "Telas autorizadas no menu:",
                    TODAS_TELAS_SISTEMA,
                    default=telas_marcas_padrao,
                )
                c_p1, c_p2 = st.columns(2)
                with c_p1:
                    perm_editar = st.checkbox(
                        "Pode alterar/editar registros", value=bool(perms_atuais.get("pode_editar", False))
                    )
                with c_p2:
                    perm_excluir = st.checkbox(
                        "Pode excluir registros", value=bool(perms_atuais.get("pode_excluir", False))
                    )

                if st.form_submit_button("💾 Salvar Permissões do Perfil", type="primary"):
                    if perfil_alvo == "Administrador" and "Usuários e Senhas" not in telas_escolhidas:
                        telas_escolhidas.append("Usuários e Senhas")
                    _salvar_permissoes_no_banco(perfil_alvo, telas_escolhidas, perm_editar, perm_excluir)
                    st.success(f"✅ Permissões do perfil '{perfil_alvo}' salvas!")
                    st.rerun()

    # --- ABA 3: ALTERAR MINHA SENHA ---
    with aba_minha_senha:
        st.subheader("🔑 Alterar Minha Senha de Acesso")
        if not pode_editar and perfil_logado != "Administrador":
            st.caption("A alteração da própria senha permanece disponível para a sua conta.")
        with st.form("form_trocar_propria_senha", clear_on_submit=True):
            senha_atual = st.text_input("Senha Atual *", type="password")
            senha_nova = st.text_input("Nova Senha (mín. 8 caracteres, letras e números) *", type="password")
            senha_conf = st.text_input("Confirmar Nova Senha *", type="password")
            btn_trocar = st.form_submit_button("💾 Atualizar Minha Senha", type="primary")

            if btn_trocar:
                ok_forca, msg_forca = validar_forca_senha(senha_nova)
                if not ok_forca:
                    st.error(msg_forca)
                elif senha_nova != senha_conf:
                    st.error("A confirmação de senha não confere com a nova senha.")
                else:
                    conn = conectar_db()
                    row_h = conn.execute(
                        "SELECT senha_hash FROM usuarios WHERE id = ?",
                        (int(st.session_state.usuario_id),),
                    ).fetchone()
                    hash_atual_db = row_h[0] if row_h else ""

                    if not verificar_senha(senha_atual, hash_atual_db):
                        conn.close()
                        st.error("A Senha Atual informada está incorreta!")
                    else:
                        conn.execute(
                            "UPDATE usuarios SET senha_hash = ?, precisa_trocar_senha = 0 WHERE id = ?",
                            (gerar_hash_senha(senha_nova), int(st.session_state.usuario_id)),
                        )
                        conn.commit()
                        conn.close()
                        st.success("✅ Sua senha foi alterada com sucesso!")
