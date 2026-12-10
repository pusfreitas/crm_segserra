from datetime import datetime, time, timedelta, date
import pandas as pd
import streamlit as st
from database import conectar_db
from utils import (
    somar_tempos_formatados,
    converter_str_data,
    converter_str_hora,
    formatar_cnpj,
)

LISTA_MODALIDADES = [
    "WhatsApp",
    "Telefone",
    "Presencial / Visita Técnica",
    "E-mail",
    "Reunião Online",
    "Outros",
]


def _limpar_estado_formulario_atividade(prefixo):
    chaves_remover = [k for k in list(st.session_state.keys()) if str(k).startswith(f"{prefixo}_")]
    for k in chaves_remover:
        del st.session_state[k]


def _renderizar_formulario_atividade(
    df_clientes,
    pode_editar=True,
    pode_excluir=False,
    ativ_atual=None,
    cliente_pre_id=None,
):
    eh_edicao = ativ_atual is not None
    ativ_id = int(ativ_atual["id"]) if eh_edicao else None
    prefixo = f"ativ_ed_{ativ_id}" if eh_edicao else "ativ_nova"

    col_voltar, col_titulo = st.columns([1.2, 3.8], vertical_alignment="center")
    with col_voltar:
        if st.button("⬅️ Voltar para Listagem", width="stretch", key=f"{prefixo}_btn_voltar"):
            _limpar_estado_formulario_atividade(prefixo)
            st.session_state["ativ_modo"] = "lista"
            st.session_state["ativ_editar_id_ativo"] = None
            st.rerun()
    with col_titulo:
        if eh_edicao:
            st.subheader(f"✏️ Atividade #{ativ_id} — {ativ_atual.get('razao_social') or 'Cliente'}")
        else:
            st.subheader("📝 Registrar Nova Atividade")

    if not eh_edicao and df_clientes.empty:
        st.warning("Cadastre pelo menos uma empresa antes de registrar atividades.")
        return

    opcoes_cli = {
        f"{r['razao_social']} | CNPJ: {formatar_cnpj(r['cnpj'])}": dict(r)
        for _, r in df_clientes.iterrows()
    }

    alvo_cli_id = ativ_atual.get("cliente_id") if eh_edicao else cliente_pre_id
    cli_lbl_inicial = next(iter(opcoes_cli.keys()), None)
    if alvo_cli_id is not None:
        encontrado = None
        for k_txt, info in opcoes_cli.items():
            if int(info["id"]) == int(alvo_cli_id):
                encontrado = k_txt
                break
        if encontrado is not None:
            cli_lbl_inicial = encontrado
        elif eh_edicao:
            fallback_lbl = f"{ativ_atual.get('razao_social') or 'Cliente'} | CNPJ: {formatar_cnpj(ativ_atual.get('cnpj') or '')}"
            opcoes_cli[fallback_lbl] = {
                "id": alvo_cli_id,
                "razao_social": ativ_atual.get("razao_social") or "Cliente",
                "cnpj": ativ_atual.get("cnpj") or "",
            }
            cli_lbl_inicial = fallback_lbl

    chaves_cli = list(opcoes_cli.keys())
    cli_key = f"{prefixo}_cliente"
    if cli_key not in st.session_state or st.session_state[cli_key] not in chaves_cli:
        st.session_state[cli_key] = cli_lbl_inicial

    data_key = f"{prefixo}_data"
    ini_key = f"{prefixo}_hora_ini"
    fim_key = f"{prefixo}_hora_fim"
    mod_key = f"{prefixo}_modalidade"
    desc_key = f"{prefixo}_descricao"

    if eh_edicao:
        st.session_state.setdefault(data_key, converter_str_data(ativ_atual.get("data")) or date.today())
        st.session_state.setdefault(ini_key, converter_str_hora(ativ_atual.get("hora_inicio"), time(9, 0)))
        st.session_state.setdefault(fim_key, converter_str_hora(ativ_atual.get("hora_fim"), time(10, 0)))
        mod_inicial = ativ_atual.get("modalidade") if ativ_atual.get("modalidade") in LISTA_MODALIDADES else "Outros"
        st.session_state.setdefault(mod_key, mod_inicial)
        st.session_state.setdefault(desc_key, str(ativ_atual.get("descricao") or ""))
    else:
        st.session_state.setdefault(data_key, date.today())
        st.session_state.setdefault(ini_key, time(9, 0))
        st.session_state.setdefault(fim_key, time(10, 0))
        st.session_state.setdefault(mod_key, LISTA_MODALIDADES[0])
        st.session_state.setdefault(desc_key, "")

    atendente_atual = (
        st.session_state.get("nome_usuario")
        or st.session_state.get("usuario_atual")
        or "Administrador"
    )

    if eh_edicao and not pode_editar:
        st.info("Seu perfil possui permissão apenas de visualização para registros já emitidos.")

    with st.container(border=True):
        cli_lbl = st.selectbox(
            "Empresa / Cliente *",
            chaves_cli,
            key=cli_key,
            disabled=not pode_editar,
        )
        cli_sel = opcoes_cli[cli_lbl]

        c1, c2, c3, c4, c5 = st.columns([1.3, 1.1, 1.1, 1.3, 1.8])
        with c1:
            data_ativ = st.date_input(
                "Data *",
                key=data_key,
                format="DD/MM/YYYY",
                disabled=not pode_editar,
            )
        with c2:
            hora_inicio = st.time_input(
                "Horário Inicial (De) *",
                step=timedelta(minutes=15),
                key=ini_key,
                disabled=not pode_editar,
            )
        with c3:
            hora_fim = st.time_input(
                "Horário Final (Até) *",
                step=timedelta(minutes=15),
                key=fim_key,
                disabled=not pode_editar,
            )

        data_ref = data_ativ or date.today()
        dt_ini = datetime.combine(data_ref, hora_inicio)
        dt_fim = datetime.combine(data_ref, hora_fim)
        segundos = int((dt_fim - dt_ini).total_seconds())

        with c4:
            if segundos > 0:
                h = segundos // 3600
                m = (segundos % 3600) // 60
                tempo_total_fmt = f"{h:02d}h {m:02d}m"
                st.metric("⏱️ Tempo Total", tempo_total_fmt)
            else:
                tempo_total_fmt = "Inválido"
                st.metric("⏱️ Tempo Total", "Inválido")

        with c5:
            modalidade = st.selectbox(
                "Modalidade *",
                LISTA_MODALIDADES,
                key=mod_key,
                disabled=not pode_editar,
            )

        descricao = st.text_area(
            "Detalhamento do Atendimento / Atividade *",
            height=110,
            placeholder="Descreva o que foi tratado, pendências levantadas ou próximos passos...",
            key=desc_key,
            disabled=not pode_editar,
        )

        if eh_edicao:
            if pode_editar and pode_excluir:
                col_save, col_del = st.columns([2.2, 1.0])
            elif pode_editar:
                col_save = st.container()
                col_del = None
            elif pode_excluir:
                col_save = None
                col_del = st.container()
            else:
                col_save = None
                col_del = None
        else:
            col_save = st.container()
            col_del = None

        if col_save is not None and pode_editar:
            with col_save:
                label_salvar = "💾 Salvar Alterações da Atividade" if eh_edicao else "💾 Salvar Registro de Atividade"
                if st.button(label_salvar, type="primary", width="stretch", key=f"{prefixo}_btn_salvar"):
                    if segundos <= 0:
                        st.error("O Horário Final ('Até') deve ser maior que o Horário Inicial ('De').")
                    elif not descricao.strip():
                        st.error("A descrição da atividade não pode ficar em branco.")
                    else:
                        str_ini = hora_inicio.strftime("%H:%M")
                        str_fim = hora_fim.strftime("%H:%M")
                        periodo_str = f"{str_ini} às {str_fim}"

                        conn = conectar_db()
                        if eh_edicao:
                            conn.execute(
                                """
                                UPDATE atividades
                                SET cliente_id = ?, data = ?, horario = ?, hora_inicio = ?,
                                    hora_fim = ?, tempo_total = ?, modalidade = ?, descricao = ?
                                WHERE id = ?
                                """,
                                (
                                    int(cli_sel["id"]),
                                    data_ref.strftime("%d/%m/%Y"),
                                    periodo_str,
                                    str_ini,
                                    str_fim,
                                    tempo_total_fmt,
                                    modalidade,
                                    descricao.strip(),
                                    ativ_id,
                                ),
                            )
                            msg_ok = f"✅ Registro de atividade #{ativ_id} atualizado com sucesso!"
                        else:
                            conn.execute(
                                """
                                INSERT INTO atividades (
                                    cliente_id, data, horario, hora_inicio, hora_fim,
                                    tempo_total, modalidade, descricao, atendente
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    int(cli_sel["id"]),
                                    data_ref.strftime("%d/%m/%Y"),
                                    periodo_str,
                                    str_ini,
                                    str_fim,
                                    tempo_total_fmt,
                                    modalidade,
                                    descricao.strip(),
                                    atendente_atual,
                                ),
                            )
                            msg_ok = f"✅ Atividade registrada para '{cli_sel['razao_social']}' ({tempo_total_fmt})!"
                        conn.commit()
                        conn.close()

                        _limpar_estado_formulario_atividade(prefixo)
                        st.session_state["ativ_modo"] = "lista"
                        st.session_state["ativ_editar_id_ativo"] = None
                        st.session_state["msg_sucesso_atividade"] = msg_ok
                        st.rerun()

        if col_del is not None and pode_excluir and eh_edicao:
            with col_del:
                if st.button("🗑️ Excluir", width="stretch", key=f"{prefixo}_btn_del"):
                    conn = conectar_db()
                    conn.execute("DELETE FROM atividades WHERE id = ?", (ativ_id,))
                    conn.commit()
                    conn.close()
                    _limpar_estado_formulario_atividade(prefixo)
                    st.session_state["ativ_modo"] = "lista"
                    st.session_state["ativ_editar_id_ativo"] = None
                    st.session_state["msg_sucesso_atividade"] = f"🗑️ Atividade #{ativ_id} excluída!"
                    st.rerun()


def renderizar_tela_atividades(pode_editar=True, pode_excluir=False):
    st.title("📝 Lançar Atividades e Atendimentos")

    if "msg_sucesso_atividade" in st.session_state:
        st.success(st.session_state.msg_sucesso_atividade)
        st.toast(st.session_state.msg_sucesso_atividade)
        del st.session_state.msg_sucesso_atividade

    st.session_state.setdefault("ativ_modo", "lista")
    st.session_state.setdefault("ativ_editar_id_ativo", None)

    # Atalho vindo de outra tela (ex.: Agenda/Funil) com cliente pré-selecionado
    pre_id = st.session_state.get("cliente_pre_selecionado_id")
    if pre_id is not None and pode_editar:
        st.session_state["cliente_pre_selecionado_id"] = None
        _limpar_estado_formulario_atividade("ativ_nova")
        st.session_state["ativ_modo"] = "nova"
        st.session_state["ativ_editar_id_ativo"] = None
        st.session_state["ativ_nova_cliente_pre_id"] = int(pre_id)

    conn = conectar_db()
    df_clientes = pd.read_sql_query(
        """
        SELECT id, cnpj, razao_social, responsavel_pf
        FROM clientes
        ORDER BY razao_social ASC
        """,
        conn,
    )
    df_atividades = pd.read_sql_query(
        """
        SELECT a.id,
               a.cliente_id,
               a.data,
               a.hora_inicio,
               a.hora_fim,
               a.tempo_total,
               c.razao_social,
               c.nome_fantasia,
               c.cnpj,
               a.modalidade,
               a.descricao,
               a.atendente
        FROM atividades a
        JOIN clientes c ON a.cliente_id = c.id
        ORDER BY a.id DESC
        """,
        conn,
    )
    conn.close()

    if st.session_state["ativ_modo"] == "nova" and pode_editar:
        _renderizar_formulario_atividade(
            df_clientes=df_clientes,
            pode_editar=pode_editar,
            pode_excluir=pode_excluir,
            ativ_atual=None,
            cliente_pre_id=st.session_state.get("ativ_nova_cliente_pre_id"),
        )
        return

    if st.session_state["ativ_modo"] == "edicao" and st.session_state.get("ativ_editar_id_ativo") is not None:
        ativ_id_ativo = int(st.session_state["ativ_editar_id_ativo"])
        df_um = df_atividades[df_atividades["id"] == ativ_id_ativo]
        if not df_um.empty:
            _renderizar_formulario_atividade(
                df_clientes=df_clientes,
                pode_editar=pode_editar,
                pode_excluir=pode_excluir,
                ativ_atual=dict(df_um.iloc[0]),
            )
            return
        st.session_state["ativ_modo"] = "lista"
        st.session_state["ativ_editar_id_ativo"] = None

    if pode_editar:
        col_top_btn, _ = st.columns([1.4, 3.6])
        with col_top_btn:
            if st.button("➕ Nova Atividade", type="primary", width="stretch", key="btn_abrir_nova_atividade"):
                _limpar_estado_formulario_atividade("ativ_nova")
                st.session_state["ativ_modo"] = "nova"
                st.session_state["ativ_editar_id_ativo"] = None
                st.rerun()

    st.divider()
    st.subheader("📋 Atividades Mais Recentes")

    if df_atividades.empty:
        st.info("Nenhuma atividade registrada até o momento.")
        return

    st.caption("Clique na caixa de seleção à esquerda de uma atividade na listagem para abrir a tela de edição.")

    f_cli, f_mod = st.columns([2.2, 1.4])
    with f_cli:
        filtro_cli_ativ = st.text_input(
            "Filtrar por Nome do Cliente",
            placeholder="Digite a razão social ou nome fantasia...",
            key="filtro_cliente_atividades",
        )
    with f_mod:
        filtro_mod_ativ = st.selectbox(
            "Filtrar por Modalidade",
            ["Todas"] + LISTA_MODALIDADES,
            key="filtro_modalidade_atividades",
        )

    df_ativ_filt = df_atividades.copy()
    if filtro_cli_ativ and filtro_cli_ativ.strip():
        termo = filtro_cli_ativ.strip().lower()
        mascara_cli = df_ativ_filt["razao_social"].fillna("").astype(str).str.lower().str.contains(termo, regex=False)
        if "nome_fantasia" in df_ativ_filt.columns:
            mascara_cli = mascara_cli | df_ativ_filt["nome_fantasia"].fillna("").astype(str).str.lower().str.contains(termo, regex=False)
        df_ativ_filt = df_ativ_filt[mascara_cli]

    if filtro_mod_ativ != "Todas":
        df_ativ_filt = df_ativ_filt[df_ativ_filt["modalidade"] == filtro_mod_ativ]

    if df_ativ_filt.empty:
        st.warning("Nenhuma atividade encontrada com os filtros selecionados.")
        return

    total_horas = somar_tempos_formatados(df_ativ_filt["tempo_total"])
    m1, m2 = st.columns(2)
    with m1:
        st.metric("Total de Registros", len(df_ativ_filt))
    with m2:
        st.metric("⏱️ Tempo Acumulado", total_horas)

    df_ativ_filt = df_ativ_filt.reset_index(drop=True)
    df_hist_exib = df_ativ_filt[
        ["id", "data", "hora_inicio", "hora_fim", "tempo_total", "razao_social", "modalidade", "descricao", "atendente"]
    ].rename(
        columns={
            "id": "ID",
            "data": "Data",
            "hora_inicio": "Início",
            "hora_fim": "Término",
            "tempo_total": "Duração",
            "razao_social": "Empresa",
            "modalidade": "Modalidade",
            "descricao": "Detalhamento",
            "atendente": "Atendente",
        }
    )

    evento = st.dataframe(
        df_hist_exib,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="tabela_atividades_selecao",
        alt="Listagem das atividades e atendimentos mais recentes",
    )
    linhas_sel = getattr(getattr(evento, "selection", None), "rows", []) or []
    if linhas_sel:
        idx_linha = linhas_sel[0]
        if 0 <= idx_linha < len(df_ativ_filt):
            ativ_id_escolhido = int(df_ativ_filt.iloc[idx_linha]["id"])
            _limpar_estado_formulario_atividade(f"ativ_ed_{ativ_id_escolhido}")
            st.session_state["ativ_modo"] = "edicao"
            st.session_state["ativ_editar_id_ativo"] = ativ_id_escolhido
            st.rerun()
