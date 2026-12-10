import streamlit as st
import pandas as pd
from datetime import datetime, time, timedelta, date
from database import (
    conectar_db,
    obter_colunas_tabela,
    CATEGORIAS_CLIENTE,
    STATUS_CLIENTE,
    obter_permissoes_perfil
)
from utils import (
    limpar_numeros,
    formatar_cep,
    formatar_cpf,
    formatar_telefone,
    converter_str_data,
    converter_str_hora,
)


def _perms_usuario_atual():
    perfil = st.session_state.get("perfil_usuario", "Comercial / Atendimento")
    return obter_permissoes_perfil(perfil)


def _resetar_selecao_tabela_clientes():
    st.session_state.tabela_clientes_nonce = int(st.session_state.get("tabela_clientes_nonce", 0)) + 1


def ir_para_lancamento_cliente(cliente_id):
    st.session_state.cliente_pre_selecionado_id = int(cliente_id)
    st.session_state.navegar_para_pendente = "Lançar Atividades"


def alterar_etapa_funil_rapido(cliente_id, nova_etapa):
    perms = _perms_usuario_atual()
    if not perms.get("pode_editar", False):
        st.error("Seu perfil não tem permissão para alterar registros já emitidos.")
        return
    conn = conectar_db()
    conn.execute("UPDATE clientes SET etapa_funil = ? WHERE id = ?", (nova_etapa, int(cliente_id)))
    conn.commit()
    conn.close()
    st.toast(f"Etapa atualizada para: {nova_etapa}")


@st.dialog("✏️ Alterar / Excluir Cadastro da Empresa", width="large", on_dismiss=_resetar_selecao_tabela_clientes)
def modal_editar_cliente(cliente_id):
    perms = _perms_usuario_atual()
    pode_editar = perms.get("pode_editar", False)
    pode_excluir = perms.get("pode_excluir", False)

    conn = conectar_db()
    df_c = pd.read_sql_query("""
        SELECT c.*, COUNT(a.id) as total_atividades 
        FROM clientes c 
        LEFT JOIN atividades a ON c.id = a.cliente_id 
        WHERE c.id = ?
        GROUP BY c.id
    """, conn, params=(int(cliente_id),))
    conn.close()

    if df_c.empty:
        st.error("Cliente não localizado.")
        return

    cliente_sel = df_c.iloc[0]
    st.markdown(f"**CNPJ:** `{cliente_sel['cnpj']}`")

    if not pode_editar:
        st.warning("Seu perfil possui permissão apenas de leitura para este cadastro.")
    if not pode_excluir:
        st.caption("Exclusão de registros restrita a perfis com permissão de exclusão.")

    with st.form(f"form_modal_cliente_{cliente_id}"):
        c1, c2, c3, c4 = st.columns([2.0, 1.4, 1.1, 1.0])
        with c1:
            nova_razao = st.text_input("Razão Social *", value=cliente_sel["razao_social"] or "")
        with c2:
            novo_fantasia = st.text_input("Nome Fantasia", value=cliente_sel["nome_fantasia"] or "")
        with c3:
            cat_atual = cliente_sel["categoria"] if cliente_sel["categoria"] in CATEGORIAS_CLIENTE else CATEGORIAS_CLIENTE[0]
            nova_categoria = st.selectbox("Categoria *", CATEGORIAS_CLIENTE, index=CATEGORIAS_CLIENTE.index(cat_atual))
        with c4:
            st_raw = cliente_sel.get("status_cliente") if "status_cliente" in cliente_sel else "Ativo"
            st_atual = st_raw if st_raw in STATUS_CLIENTE else "Ativo"
            novo_status = st.selectbox("Status *", STATUS_CLIENTE, index=STATUS_CLIENTE.index(st_atual))

        r1, r2, r3, r4 = st.columns([1.6, 1.2, 1.3, 1.5])
        with r1:
            novo_resp = st.text_input("Responsável (PF) *", value=cliente_sel["responsavel_pf"] or "")
        with r2:
            cpf_ini = cliente_sel["cpf_responsavel"] if "cpf_responsavel" in cliente_sel else ""
            novo_cpf_resp = st.text_input(
                "CPF Responsável",
                value=formatar_cpf(cpf_ini or "")[:14],
                max_chars=14,
                placeholder="000.000.000-00",
            )
        with r3:
            novo_tel = st.text_input("Telefone / WhatsApp", value=formatar_telefone(cliente_sel["telefone"] or ""))
        with r4:
            novo_email = st.text_input("E-mail", value=cliente_sel["email"] or "")

        st.markdown("##### 🏭 CNAEs Vinculados à Empresa")
        novo_cnae_prin = st.text_input("CNAE Principal", value=cliente_sel["cnae_principal"] or "")
        novos_cnaes_sec = st.text_area("CNAEs Secundários", value=cliente_sel["cnaes_secundarios"] or "", height=85)

        st.markdown("##### 📍 Endereço")
        e1, e2, e3, e4 = st.columns([1.3, 3, 1, 1.5])
        with e1:
            novo_cep = st.text_input("CEP", value=formatar_cep(cliente_sel["cep"] or ""))
        with e2:
            novo_log = st.text_input("Logradouro", value=cliente_sel["logradouro"] or "")
        with e3:
            novo_num = st.text_input("Número", value=cliente_sel["numero"] or "")
        with e4:
            novo_comp = st.text_input("Complemento", value=cliente_sel["complemento"] or "")

        e5, e6, e7 = st.columns([2.5, 2.5, 1])
        with e5:
            novo_bairro = st.text_input("Bairro", value=cliente_sel["bairro"] or "")
        with e6:
            nova_cidade = st.text_input("Cidade", value=cliente_sel["cidade"] or "")
        with e7:
            nova_uf = st.text_input("UF", value=cliente_sel["uf"] or "", max_chars=2)

        obs_ini = cliente_sel["observacoes"] if "observacoes" in cliente_sel else ""
        novas_obs = st.text_area(
            "Observações",
            value=str(obs_ini or "")[:1000],
            max_chars=1000,
            height=85,
        )

        col_alt, col_exc, col_fechar = st.columns([1.4, 1.2, 1.0])
        with col_alt:
            btn_alterar = st.form_submit_button(
                "💾 Salvar Alterações",
                width="stretch",
                type="primary",
                disabled=not pode_editar
            )
        with col_exc:
            btn_excluir = st.form_submit_button(
                "🗑️ Excluir Cadastro",
                width="stretch",
                disabled=not pode_excluir
            )
        with col_fechar:
            btn_fechar = st.form_submit_button(
                "Fechar",
                width="stretch"
            )

        if btn_fechar:
            _resetar_selecao_tabela_clientes()
            st.rerun()

        if btn_alterar:
            cpf_limpo_m = limpar_numeros(novo_cpf_resp)
            if not pode_editar:
                st.error("Seu perfil não tem permissão para alterar cadastros.")
            elif novo_cpf_resp.strip() and len(cpf_limpo_m) != 11:
                st.error("CPF do Responsável inválido. Informe os 11 dígitos no formato 000.000.000-00.")
            elif not nova_razao.strip() or not novo_resp.strip():
                st.error("Os campos 'Razão Social' e 'Responsável (PF)' são obrigatórios.")
            else:
                conn = conectar_db()
                cols_cli = obter_colunas_tabela(conn, "clientes")
                if "observacoes" not in cols_cli:
                    conn.execute("ALTER TABLE clientes ADD COLUMN observacoes TEXT DEFAULT ''")
                conn.execute("""
                    UPDATE clientes 
                    SET razao_social=?, nome_fantasia=?, responsavel_pf=?, cpf_responsavel=?,
                        telefone=?, email=?, cep=?, logradouro=?, numero=?, complemento=?, 
                        bairro=?, cidade=?, uf=?, categoria=?, status_cliente=?,
                        cnae_principal=?, cnaes_secundarios=?, observacoes=?
                    WHERE id=?
                """, (
                    nova_razao.strip(), novo_fantasia.strip(), novo_resp.strip(),
                    formatar_cpf(cpf_limpo_m)[:14] if cpf_limpo_m else "",
                    formatar_telefone(novo_tel)[:16], novo_email.strip(), formatar_cep(novo_cep), novo_log.strip(),
                    novo_num.strip(), novo_comp.strip(), novo_bairro.strip(), nova_cidade.strip(),
                    nova_uf.strip().upper(), nova_categoria, novo_status,
                    novo_cnae_prin.strip(), novos_cnaes_sec.strip(), novas_obs.strip()[:1000],
                    int(cliente_sel["id"])
                ))
                conn.commit()
                conn.close()
                _resetar_selecao_tabela_clientes()
                st.session_state.msg_sucesso_cadastro = f"✅ Cadastro '{nova_razao.strip()}' foi alterado com sucesso!"
                st.rerun()

        if btn_excluir:
            if not pode_excluir:
                st.error("Seu perfil não tem permissão para excluir registros.")
            elif int(cliente_sel["total_atividades"]) > 0:
                st.error(f"Bloqueado: Este cliente possui {cliente_sel['total_atividades']} atividade(s) vinculada(s) e não pode ser excluído!")
            else:
                conn = conectar_db()
                conn.execute("DELETE FROM clientes WHERE id=?", (int(cliente_sel["id"]),))
                conn.commit()
                conn.close()
                _resetar_selecao_tabela_clientes()
                st.session_state.msg_sucesso_cadastro = "🗑️ Cliente excluído com sucesso!"
                st.rerun()


def renderizar_edicao_atividade(df_atividades, sufixo_key):
    if df_atividades.empty:
        return

    perms = _perms_usuario_atual()
    pode_editar = perms.get("pode_editar", False)

    with st.expander("✏️ Editar Registro de Atividade Existente", expanded=False):
        if not pode_editar:
            st.warning("Seu perfil não tem permissão para alterar registros já emitidos.")
            return

        opcoes_ativ = {}
        for _, row in df_atividades.iterrows():
            empresa_lbl = f" - {row['Empresa']}" if "Empresa" in row else ""
            resumo = str(row.get("Detalhamento", row.get("Detalhamento do Atendimento", "")))[:45]
            label = f"ID #{row['ID']} | {row['Data']} ({row['Início']} às {row['Término']}){empresa_lbl} | {row['Modalidade']} - {resumo}..."
            opcoes_ativ[label] = row

        ativ_selecionada_lbl = st.selectbox(
            "Selecione o lançamento que deseja editar:",
            list(opcoes_ativ.keys()),
            key=f"sel_edit_ativ_{sufixo_key}"
        )
        ativ_row = opcoes_ativ[ativ_selecionada_lbl]
        ativ_id = int(ativ_row["ID"])

        c1, c2, c3, c4, c5 = st.columns([1.3, 1.1, 1.1, 1.3, 1.8])
        with c1:
            nova_data = st.date_input(
                "Data *",
                value=converter_str_data(ativ_row["Data"]) or date.today(),
                key=f"ed_data_{sufixo_key}_{ativ_id}"
            )
        with c2:
            novo_inicio = st.time_input(
                "Horário Inicial (De) *",
                value=converter_str_hora(ativ_row["Início"], time(10, 0)),
                step=timedelta(minutes=15),
                key=f"ed_ini_{sufixo_key}_{ativ_id}"
            )
        with c3:
            novo_fim = st.time_input(
                "Horário Final (Até) *",
                value=converter_str_hora(ativ_row["Término"], time(12, 0)),
                step=timedelta(minutes=15),
                key=f"ed_fim_{sufixo_key}_{ativ_id}"
            )

        dt_ini = datetime.combine(nova_data, novo_inicio)
        dt_fim = datetime.combine(nova_data, novo_fim)
        segundos = int((dt_fim - dt_ini).total_seconds())

        with c4:
            if segundos > 0:
                h = segundos // 3600
                m = (segundos % 3600) // 60
                novo_tempo_fmt = f"{h:02d}h {m:02d}m"
                st.metric("⏱️ Novo Tempo", novo_tempo_fmt)
            else:
                novo_tempo_fmt = "Inválido"
                st.metric("⏱️ Novo Tempo", "Inválido")

        lista_modalidades = ["WhatsApp", "Telefone", "Presencial / Visita Técnica", "E-mail", "Reunião Online", "Outros"]
        mod_atual = ativ_row["Modalidade"] if ativ_row["Modalidade"] in lista_modalidades else "Outros"
        with c5:
            nova_mod = st.selectbox(
                "Modalidade *",
                lista_modalidades,
                index=lista_modalidades.index(mod_atual),
                key=f"ed_mod_{sufixo_key}_{ativ_id}"
            )

        texto_atual = ativ_row.get("Detalhamento", ativ_row.get("Detalhamento do Atendimento", ""))
        nova_desc = st.text_area(
            "Detalhamento da atividade *",
            value=texto_atual,
            height=100,
            key=f"ed_desc_{sufixo_key}_{ativ_id}"
        )

        if st.button("💾 Salvar Alterações da Atividade", key=f"btn_salvar_ativ_{sufixo_key}_{ativ_id}", type="primary", use_container_width=True):
            if segundos <= 0:
                st.error("O Horário Final ('Até') deve ser maior que o Horário Inicial ('De').")
            elif not nova_desc.strip():
                st.error("A descrição da atividade não pode ficar em branco.")
            else:
                str_ini = novo_inicio.strftime("%H:%M")
                str_fim = novo_fim.strftime("%H:%M")
                periodo = f"{str_ini} às {str_fim}"

                conn = conectar_db()
                conn.execute("""
                    UPDATE atividades
                    SET data=?, horario=?, hora_inicio=?, hora_fim=?, tempo_total=?, modalidade=?, descricao=?
                    WHERE id=?
                """, (
                    nova_data.strftime("%d/%m/%Y"),
                    periodo,
                    str_ini,
                    str_fim,
                    novo_tempo_fmt,
                    nova_mod,
                    nova_desc.strip(),
                    ativ_id
                ))
                conn.commit()
                conn.close()
                st.session_state.msg_sucesso_atividade = f"✅ Registro de atividade #{ativ_id} atualizado com sucesso!"
                st.rerun()