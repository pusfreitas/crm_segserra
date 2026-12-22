import json
import re
import uuid
from datetime import date, time, timedelta, datetime
import pandas as pd
import streamlit as st
from database import (
    conectar_db,
    obter_medida_padrao_por_codigo,
    obter_modelo_checklist,
    obter_modelo_checklist_padrao,
    salvar_modelo_checklist,
)
from relatorio_checklist import (
    STATUS_MEDIDA_OPCOES,
    extrair_medidas_do_checklist,
    gerar_pdf_relatorio_medidas_bytes,
    montar_consideracoes_iniciais,
    montar_html_relatorio_medidas,
)
from utils import converter_str_data, converter_str_hora, formatar_cnpj

OPCOES_RESPOSTA = ["Sim", "Não", "Não aplicável"]
ROTULOS_RESPOSTA = {
    "Sim": "S · Sim",
    "Não": "N · Não",
    "Não aplicável": "N.A.",
}


def _limpar_estado_prefixo(prefixo):
    chaves = [k for k in list(st.session_state.keys()) if str(k).startswith(f"{prefixo}_")]
    for k in chaves:
        del st.session_state[k]


def _validar_intervalo_horario(hora_de, hora_ate):
    """Garante que a hora final seja estritamente maior que a hora inicial."""
    if not isinstance(hora_de, time) or not isinstance(hora_ate, time):
        return False, "Informe horários válidos para 'De' e 'Até'."
    dt_ini = datetime.combine(date.today(), hora_de)
    dt_fim = datetime.combine(date.today(), hora_ate)
    if dt_fim <= dt_ini:
        return False, "O horário final ('Até') não pode ser menor ou igual ao horário inicial ('De')."
    return True, ""


def _sugerir_proximo_codigo(perguntas, idx_grupo):
    """Gera o próximo código sugerido (ex.: 1.4 ou 15.7) com base nas perguntas do grupo."""
    if perguntas:
        ultimo = str(perguntas[-1].get("codigo") or "").strip()
        if "." in ultimo:
            pref, suf = ultimo.rsplit(".", 1)
            if suf.isdigit():
                return f"{pref}.{int(suf) + 1}"
    return f"{idx_grupo + 1}.{len(perguntas) + 1}"


def _garantir_uids_modelo(grupos):
    normalizados = []
    for g_idx, g in enumerate(grupos or []):
        gid = str(g.get("id") or f"grp_{uuid.uuid4().hex[:6]}")
        titulo = str(g.get("titulo") or f"Grupo {g_idx + 1}").strip()
        ativo = bool(g.get("ativo", True))
        pergs = []
        for p_idx, p in enumerate(g.get("perguntas") or []):
            cod_p = str(p.get("codigo") or f"{g_idx + 1}.{p_idx + 1}").strip()
            if "medida_padrao" in p:
                med_p = str(p.get("medida_padrao") or "").strip()
            else:
                med_p = obter_medida_padrao_por_codigo(cod_p)
            pergs.append(
                {
                    "uid": str(p.get("uid") or uuid.uuid4().hex[:8]),
                    "codigo": cod_p,
                    "texto": str(p.get("texto") or "").strip(),
                    "medida_padrao": med_p,
                }
            )
        normalizados.append(
            {
                "uid": str(g.get("uid") or uuid.uuid4().hex[:8]),
                "id": gid,
                "titulo": titulo,
                "ativo": ativo,
                "perguntas": pergs,
            }
        )
    return normalizados


def _limpar_uids_para_salvar(grupos):
    saida = []
    for g in grupos:
        titulo = str(g.get("titulo") or "").strip()
        if not titulo:
            continue
        pergs_limpas = []
        for p in g.get("perguntas") or []:
            txt = str(p.get("texto") or "").strip()
            cod = str(p.get("codigo") or "").strip()
            med = str(p.get("medida_padrao") or "").strip()
            if txt:
                pergs_limpas.append(
                    {
                        "codigo": cod or "Item",
                        "texto": txt,
                        "medida_padrao": med,
                    }
                )
        saida.append(
            {
                "id": str(g.get("id") or f"grp_{uuid.uuid4().hex[:6]}"),
                "titulo": titulo,
                "ativo": bool(g.get("ativo", True)),
                "perguntas": pergs_limpas,
            }
        )
    return saida


def _resolver_grupos_checklist(chk_atual, modelo_atual, respostas_salvas):
    """Determina os grupos/perguntas a exibir: usa o snapshot salvo (na edição) ou o modelo ativo atual."""
    grupos_base = None
    if chk_atual is not None:
        raw_snap = str(chk_atual.get("modelo_snapshot_json") or "").strip()
        if raw_snap:
            try:
                parsed = json.loads(raw_snap)
                if isinstance(parsed, list) and parsed:
                    grupos_base = parsed
            except Exception:
                grupos_base = None

    if grupos_base is None:
        grupos_base = [g for g in modelo_atual if g.get("ativo", True) and (g.get("perguntas") or [])]

    grupos = _garantir_uids_modelo(grupos_base)

    # Preserva respostas legadas cujos códigos não estejam mais no modelo
    if respostas_salvas:
        codigos_presentes = {
            p["codigo"]
            for g in grupos
            for p in g.get("perguntas") or []
        }
        extras = [
            {"uid": uuid.uuid4().hex[:8], "codigo": str(cod), "texto": f"Item {cod} (registro anterior)"}
            for cod in respostas_salvas.keys()
            if str(cod) not in codigos_presentes
        ]
        if extras:
            grupos.append(
                {
                    "uid": uuid.uuid4().hex[:8],
                    "id": "legado_extra",
                    "titulo": "Outros Itens (Registro Anterior)",
                    "ativo": True,
                    "perguntas": extras,
                }
            )
    return grupos


def _cb_adicionar_pergunta_grupo(guid):
    grupos = st.session_state.get("chk_modelo_rascunho") or []
    g_idx = next((i for i, g in enumerate(grupos) if g.get("uid") == guid), None)
    if g_idx is None:
        return
    pergs = grupos[g_idx]["perguntas"]
    prox_cod = _sugerir_proximo_codigo(pergs, g_idx)
    pergs.append(
        {
            "uid": uuid.uuid4().hex[:8],
            "codigo": prox_cod,
            "texto": "",
            "medida_padrao": "",
        }
    )


def _cb_remover_pergunta_grupo(guid, puid):
    grupos = st.session_state.get("chk_modelo_rascunho") or []
    g_idx = next((i for i, g in enumerate(grupos) if g.get("uid") == guid), None)
    if g_idx is None:
        return
    pergs = grupos[g_idx]["perguntas"]
    grupos[g_idx]["perguntas"] = [p for p in pergs if p.get("uid") != puid]
    st.toast("Pergunta removida. Clique em Salvar Modelo para confirmar.")


@st.fragment
def _renderizar_perguntas_grupo_fragment(prefixo, guid):
    """Renderiza e edita perguntas de um grupo sem recarregar a página inteira."""
    grupos = st.session_state.get("chk_modelo_rascunho") or []
    g_idx = next((i for i, g in enumerate(grupos) if g.get("uid") == guid), None)
    if g_idx is None:
        return
    grp = grupos[g_idx]
    pergs = grp["perguntas"]

    st.caption(f"**Perguntas e Medidas Padrão deste grupo** ({len(pergs)} item(ns))")

    for p_idx, perg in enumerate(pergs):
        puid = perg["uid"]
        cod_key = f"{prefixo}_pcod_{puid}"
        txt_key = f"{prefixo}_ptxt_{puid}"
        med_key = f"{prefixo}_pmed_{puid}"
        st.session_state.setdefault(cod_key, perg["codigo"])
        st.session_state.setdefault(txt_key, perg["texto"])
        st.session_state.setdefault(med_key, str(perg.get("medida_padrao") or ""))

        cp1, cp2, cp3 = st.columns([0.9, 4.2, 0.5], vertical_alignment="bottom")
        with cp1:
            perg["codigo"] = st.text_input(
                "Item",
                key=cod_key,
                label_visibility="visible" if p_idx == 0 else "collapsed",
            )
        with cp2:
            perg["texto"] = st.text_input(
                "Pergunta / Verificação",
                key=txt_key,
                placeholder="Digite a pergunta de verificação...",
                label_visibility="visible" if p_idx == 0 else "collapsed",
            )
        with cp3:
            st.button(
                "✖",
                key=f"{prefixo}_delp_{puid}",
                help="Remover pergunta",
                width="stretch",
                on_click=_cb_remover_pergunta_grupo,
                args=(guid, puid),
            )

        cm_esp, cm_med = st.columns([0.9, 4.7])
        with cm_med:
            perg["medida_padrao"] = st.text_input(
                f"Medida padrão se 'Não' ({perg['codigo']})",
                key=med_key,
                placeholder="Medida padrão para o relatório quando respondido 'Não' (opcional)...",
                label_visibility="collapsed",
            )

    st.button(
        "➕ Adicionar Pergunta",
        key=f"{prefixo}_addp_{guid}",
        on_click=_cb_adicionar_pergunta_grupo,
        args=(guid,),
    )


def _renderizar_editor_modelo_checklist():
    prefixo = "chk_mod"
    col_voltar, col_titulo, col_rest = st.columns([1.2, 2.8, 1.3], vertical_alignment="center")
    with col_voltar:
        if st.button("⬅️ Voltar para Listagem", width="stretch", key=f"{prefixo}_btn_voltar"):
            _limpar_estado_prefixo(prefixo)
            st.session_state.pop("chk_modelo_rascunho", None)
            st.session_state["chk_modo"] = "lista"
            st.rerun()
    with col_titulo:
        st.subheader("⚙️ Modelo de Questionário (Grupos e Perguntas)")
    with col_rest:
        if st.button("🔄 Restaurar Padrão", width="stretch", key=f"{prefixo}_btn_restaurar"):
            _limpar_estado_prefixo(prefixo)
            st.session_state["chk_modelo_rascunho"] = _garantir_uids_modelo(obter_modelo_checklist_padrao())
            st.toast("Modelo padrão SegSerra carregado no editor. Clique em Salvar Modelo para aplicar.")
            st.rerun()

    st.caption(
        "Edite títulos, adicione/exclua grupos ou perguntas, defina a **Medida padrão (quando respondido 'Não')** "
        "que entra automaticamente no Relatório de Medidas de Segurança e clique em **Salvar Modelo do Questionário**. "
        "Checklists já emitidos mantêm o histórico original intacto."
    )

    if "chk_modelo_rascunho" not in st.session_state:
        st.session_state["chk_modelo_rascunho"] = _garantir_uids_modelo(obter_modelo_checklist())

    grupos = st.session_state["chk_modelo_rascunho"]

    # Adicionar novo grupo
    novo_grp_key = f"{prefixo}_novo_grupo_titulo"
    if st.session_state.pop(f"{prefixo}_limpar_novo_grupo", False):
        st.session_state[novo_grp_key] = ""

    with st.container(border=True):
        c_ng1, c_ng2 = st.columns([3.2, 1.3], vertical_alignment="bottom")
        with c_ng1:
            novo_grupo_tit = st.text_input(
                "Novo Grupo de Verificação",
                placeholder="Ex.: NR-17 – ERGONOMIA",
                key=novo_grp_key,
            )
        with c_ng2:
            if st.button("➕ Adicionar Grupo", width="stretch", key=f"{prefixo}_btn_add_grupo"):
                if not novo_grupo_tit.strip():
                    st.warning("Informe o título do novo grupo.")
                else:
                    novo_idx = len(grupos) + 1
                    grupos.append(
                        {
                            "uid": uuid.uuid4().hex[:8],
                            "id": f"grp_{uuid.uuid4().hex[:6]}",
                            "titulo": novo_grupo_tit.strip(),
                            "ativo": True,
                            "perguntas": [
                                {
                                    "uid": uuid.uuid4().hex[:8],
                                    "codigo": f"{novo_idx}.1",
                                    "texto": "",
                                    "medida_padrao": "",
                                }
                            ],
                        }
                    )
                    st.session_state[f"{prefixo}_limpar_novo_grupo"] = True
                    st.rerun()

    total_perguntas = sum(len(g.get("perguntas") or []) for g in grupos)
    ativos_cnt = sum(1 for g in grupos if g.get("ativo", True))
    st.caption(f"**{len(grupos)} grupo(s)** ({ativos_cnt} ativo(s)) · **{total_perguntas} pergunta(s)** no modelo.")

    acao_pendente = None

    for g_idx, grp in enumerate(grupos):
        guid = grp["uid"]
        tit_key = f"{prefixo}_gtit_{guid}"
        atv_key = f"{prefixo}_gatv_{guid}"
        st.session_state.setdefault(tit_key, grp["titulo"])
        st.session_state.setdefault(atv_key, bool(grp.get("ativo", True)))

        status_ico = "🟢" if st.session_state[atv_key] else "⚪"
        titulo_exp = st.session_state[tit_key] or f"Grupo #{g_idx + 1}"
        # Rótulo sem contador de perguntas + fragment interno evita recolher/recarregar ao adicionar perguntas
        with st.expander(
            f"{status_ico} {titulo_exp}",
            expanded=False,
        ):
            cg1, cg2, cg3, cg4, cg5 = st.columns([3.0, 0.9, 0.45, 0.45, 0.9], vertical_alignment="bottom")
            with cg1:
                grp["titulo"] = st.text_input("Título do Grupo", key=tit_key)
            with cg2:
                grp["ativo"] = st.toggle("Ativo", key=atv_key)
            with cg3:
                if st.button("⬆️", key=f"{prefixo}_up_{guid}", disabled=g_idx == 0, help="Mover grupo para cima", width="stretch"):
                    acao_pendente = ("subir_grupo", g_idx)
            with cg4:
                if st.button("⬇️", key=f"{prefixo}_dn_{guid}", disabled=g_idx == len(grupos) - 1, help="Mover grupo para baixo", width="stretch"):
                    acao_pendente = ("descer_grupo", g_idx)
            with cg5:
                if st.button("🗑️ Grupo", key=f"{prefixo}_delg_{guid}", disabled=len(grupos) <= 1, width="stretch"):
                    acao_pendente = ("excluir_grupo", g_idx)

            _renderizar_perguntas_grupo_fragment(prefixo, guid)

    if acao_pendente is not None:
        tipo_ac = acao_pendente[0]
        if tipo_ac == "subir_grupo":
            i = acao_pendente[1]
            grupos[i - 1], grupos[i] = grupos[i], grupos[i - 1]
        elif tipo_ac == "descer_grupo":
            i = acao_pendente[1]
            grupos[i + 1], grupos[i] = grupos[i], grupos[i + 1]
        elif tipo_ac == "excluir_grupo":
            removido = grupos.pop(acao_pendente[1])
            st.toast(f"Grupo '{removido.get('titulo', '')}' removido. Clique em Salvar Modelo para confirmar.")
        st.rerun()

    st.divider()
    if st.button("💾 Salvar Modelo do Questionário", type="primary", width="stretch", key=f"{prefixo}_btn_salvar_modelo"):
        # Garante sincronia dos campos editados nos fragments antes de salvar
        for g_sync in grupos:
            for p_sync in g_sync.get("perguntas") or []:
                puid_s = p_sync.get("uid")
                if puid_s:
                    if f"{prefixo}_pcod_{puid_s}" in st.session_state:
                        p_sync["codigo"] = st.session_state[f"{prefixo}_pcod_{puid_s}"]
                    if f"{prefixo}_ptxt_{puid_s}" in st.session_state:
                        p_sync["texto"] = st.session_state[f"{prefixo}_ptxt_{puid_s}"]
                    if f"{prefixo}_pmed_{puid_s}" in st.session_state:
                        p_sync["medida_padrao"] = st.session_state[f"{prefixo}_pmed_{puid_s}"]
        grupos_limpos = _limpar_uids_para_salvar(grupos)
        qtd_pergs_validas = sum(len(g["perguntas"]) for g in grupos_limpos)
        if not grupos_limpos or qtd_pergs_validas == 0:
            st.error("O modelo precisa ter pelo menos um grupo com uma pergunta preenchida.")
        else:
            salvar_modelo_checklist(grupos_limpos)
            _limpar_estado_prefixo(prefixo)
            st.session_state.pop("chk_modelo_rascunho", None)
            st.session_state["chk_modo"] = "lista"
            st.session_state["msg_sucesso_checklist"] = (
                f"✅ Modelo de questionário salvo ({len(grupos_limpos)} grupo(s) e {qtd_pergs_validas} pergunta(s))!"
            )
            st.rerun()


def _fechar_modal_exclusao_checklist():
    st.session_state.pop("chk_modal_excluir", None)


@st.dialog("🗑️ Confirmar exclusão do checklist", on_dismiss=_fechar_modal_exclusao_checklist)
def _modal_confirmar_exclusao_checklist():
    info = st.session_state.get("chk_modal_excluir")
    if not info:
        st.rerun()
        return

    chk_id = int(info["id"])
    empresa = str(info.get("empresa") or "Cliente")
    prefixo = str(info.get("prefixo") or f"chk_ed_{chk_id}")

    st.warning(
        f"⚠️ Tem certeza que deseja excluir definitivamente o **Checklist #{chk_id}** "
        f"(**{empresa}**)?\n\nEsta ação não pode ser desfeita."
    )
    cd1, cd2 = st.columns([1.4, 1.0])
    with cd1:
        if st.button(
            "🗑️ Sim, excluir definitivamente",
            type="primary",
            width="stretch",
            key=f"btn_modal_conf_del_chk_{chk_id}",
        ):
            conn = conectar_db()
            conn.execute("DELETE FROM checklists_visita WHERE id = ?", (chk_id,))
            conn.commit()
            conn.close()
            _fechar_modal_exclusao_checklist()
            _limpar_estado_prefixo(prefixo)
            st.session_state["chk_modo"] = "lista"
            st.session_state["chk_editar_id_ativo"] = None
            st.session_state["msg_sucesso_checklist"] = f"🗑️ Checklist #{chk_id} excluído com sucesso!"
            st.rerun()
    with cd2:
        if st.button("Cancelar", width="stretch", key=f"btn_modal_canc_del_chk_{chk_id}"):
            _fechar_modal_exclusao_checklist()
            st.rerun()


def _fechar_modal_pos_salvar_checklist():
    st.session_state.pop("chk_pos_salvar_relatorio", None)


@st.dialog("✅ Checklist salvo!", on_dismiss=_fechar_modal_pos_salvar_checklist)
def _modal_pos_salvar_relatorio_checklist():
    info = st.session_state.get("chk_pos_salvar_relatorio")
    if not info:
        st.rerun()
        return

    st.success(info["msg"])
    st.write(
        f"Deseja abrir agora o **Relatório de Medidas de Segurança** do "
        f"**Checklist #{info['id']}** (**{info['empresa']}**) para visualizar e baixar em PDF?"
    )
    c1, c2 = st.columns([1.5, 1.0])
    with c1:
        if st.button(
            "📄 Abrir Relatório de Medidas",
            type="primary",
            width="stretch",
            key=f"btn_modal_abrir_rel_chk_{info['id']}",
        ):
            cid = int(info["id"])
            _fechar_modal_pos_salvar_checklist()
            _limpar_estado_prefixo(f"chk_rel_{cid}")
            st.session_state["chk_modo"] = "relatorio"
            st.session_state["chk_editar_id_ativo"] = cid
            st.rerun()
    with c2:
        if st.button("Agora não", width="stretch", key=f"btn_modal_fechar_rel_chk_{info['id']}"):
            _fechar_modal_pos_salvar_checklist()
            st.rerun()


def _slug_arquivo(texto):
    limpo = re.sub(r"[^A-Za-z0-9]+", "_", str(texto or "Empresa")).strip("_")
    return limpo[:45] or "Empresa"


def _renderizar_relatorio_checklist(chk_atual, modelo_atual, pode_editar=True):
    chk_id = int(chk_atual["ID"])
    empresa = str(chk_atual.get("Empresa") or "Empresa")
    data_visita = str(chk_atual.get("Data") or "-")
    prefixo = f"chk_rel_{chk_id}"

    col_v1, col_v2, col_tit = st.columns([1.15, 0.95, 2.9], vertical_alignment="center")
    with col_v1:
        if st.button("⬅️ Voltar ao Checklist", width="stretch", key=f"{prefixo}_btn_voltar_ed"):
            _limpar_estado_prefixo(prefixo)
            st.session_state["chk_modo"] = "edicao"
            st.session_state["chk_editar_id_ativo"] = chk_id
            st.rerun()
    with col_v2:
        if st.button("📋 Listagem", width="stretch", key=f"{prefixo}_btn_voltar_lista"):
            _limpar_estado_prefixo(prefixo)
            st.session_state["chk_modo"] = "lista"
            st.session_state["chk_editar_id_ativo"] = None
            st.rerun()
    with col_tit:
        st.subheader(f"📄 Relatório de Medidas de Segurança — #{chk_id}")

    chave_init = f"{prefixo}_inicializado"
    chave_meds = f"{prefixo}_medidas"
    chave_resp = f"{prefixo}_resp_aval"
    chave_cons = f"{prefixo}_consideracoes"

    if chave_init not in st.session_state:
        salvo_dict = None
        raw_rel = str(chk_atual.get("relatorio_medidas_json") or "").strip()
        if raw_rel:
            try:
                parsed = json.loads(raw_rel)
                if isinstance(parsed, dict) and isinstance(parsed.get("medidas"), list):
                    salvo_dict = parsed
            except Exception:
                salvo_dict = None

        if salvo_dict is not None:
            medidas_base = salvo_dict.get("medidas") or []
            resp_base = str(salvo_dict.get("responsavel_avaliacao") or "").strip() or (
                str(chk_atual.get("Responsável Técnico") or "").strip() or "Equipe SegSerra"
            )
            cons_base = str(salvo_dict.get("consideracoes_finais") or "").strip() or montar_consideracoes_iniciais(
                chk_atual.get("Observações")
            )
        else:
            medidas_base = extrair_medidas_do_checklist(chk_atual, modelo_atual=modelo_atual)
            resp_base = str(chk_atual.get("Responsável Técnico") or "").strip() or "Equipe SegSerra"
            cons_base = montar_consideracoes_iniciais(chk_atual.get("Observações"))

        st.session_state[chave_meds] = [
            {
                "uid": uuid.uuid4().hex[:8],
                "medida": str(m.get("medida") or ""),
                "responsavel": str(m.get("responsavel") or "Empresa"),
                "prazo": str(m.get("prazo") or "A definir"),
                "status": str(m.get("status") or "Pendente")
                if str(m.get("status") or "Pendente") in STATUS_MEDIDA_OPCOES
                else "Pendente",
            }
            for m in medidas_base
        ]
        st.session_state[chave_resp] = resp_base
        st.session_state[chave_cons] = cons_base
        st.session_state[chave_init] = True

    medidas_lista = st.session_state[chave_meds]

    st.caption(
        f"**Empresa:** {empresa} · **Data da avaliação:** {data_visita} · "
        f"**Itens no plano:** {sum(1 for m in medidas_lista if str(m.get('medida') or '').strip())} "
        "(extraídos automaticamente das respostas **Não**, **Observações dos grupos** e **Não Conformidades**)."
    )

    # Personalização opcional antes de gerar o PDF
    with st.expander("✏️ Personalizar Medidas, Prazos, Responsável e Considerações (opcional)", expanded=False):
        resp_aval = st.text_input(
            "Responsável pela avaliação",
            key=chave_resp,
            placeholder="Ex.: Equipe SegSerra",
            disabled=not pode_editar,
        )

        st.markdown("**Plano de Medidas de Segurança**")
        remover_idx = None
        for idx_m, med in enumerate(medidas_lista):
            muid = med["uid"]
            k_med = f"{prefixo}_m_txt_{muid}"
            k_res = f"{prefixo}_m_res_{muid}"
            k_prz = f"{prefixo}_m_prz_{muid}"
            k_sta = f"{prefixo}_m_sta_{muid}"
            st.session_state.setdefault(k_med, med["medida"])
            st.session_state.setdefault(k_res, med["responsavel"])
            st.session_state.setdefault(k_prz, med["prazo"])
            st.session_state.setdefault(k_sta, med["status"] if med["status"] in STATUS_MEDIDA_OPCOES else "Pendente")

            cm1, cm2, cm3, cm4, cm5 = st.columns([2.8, 1.0, 0.95, 1.0, 0.4], vertical_alignment="bottom")
            with cm1:
                med["medida"] = st.text_input(
                    f"Item {idx_m + 1:02d} — Medida",
                    key=k_med,
                    placeholder="Descreva a medida de segurança recomendada...",
                    disabled=not pode_editar,
                )
            with cm2:
                med["responsavel"] = st.text_input(
                    "Responsável",
                    key=k_res,
                    label_visibility="visible" if idx_m == 0 else "collapsed",
                    disabled=not pode_editar,
                )
            with cm3:
                med["prazo"] = st.text_input(
                    "Prazo",
                    key=k_prz,
                    label_visibility="visible" if idx_m == 0 else "collapsed",
                    disabled=not pode_editar,
                )
            with cm4:
                med["status"] = st.selectbox(
                    "Status",
                    STATUS_MEDIDA_OPCOES,
                    key=k_sta,
                    label_visibility="visible" if idx_m == 0 else "collapsed",
                    disabled=not pode_editar,
                )
            with cm5:
                if pode_editar and st.button("✖", key=f"{prefixo}_m_rem_{muid}", help="Remover medida", width="stretch"):
                    remover_idx = idx_m

        if remover_idx is not None:
            medidas_lista.pop(remover_idx)
            st.rerun()

        if pode_editar and st.button("➕ Adicionar Medida", key=f"{prefixo}_btn_add_med"):
            medidas_lista.append(
                {
                    "uid": uuid.uuid4().hex[:8],
                    "medida": "",
                    "responsavel": "Empresa",
                    "prazo": "A definir",
                    "status": "Pendente",
                }
            )
            st.rerun()

        consideracoes = st.text_area(
            "3. Considerações Finais",
            key=chave_cons,
            height=150,
            disabled=not pode_editar,
        )

    medidas_finais = [
        {
            "medida": str(m.get("medida") or "").strip(),
            "responsavel": str(m.get("responsavel") or "Empresa").strip() or "Empresa",
            "prazo": str(m.get("prazo") or "A definir").strip() or "A definir",
            "status": str(m.get("status") or "Pendente").strip() or "Pendente",
        }
        for m in medidas_lista
        if str(m.get("medida") or "").strip()
    ]

    html_relatorio = montar_html_relatorio_medidas(
        razao_social=empresa,
        data_visita=data_visita,
        responsavel_avaliacao=resp_aval,
        medidas=medidas_finais,
        consideracoes_finais=consideracoes,
    )
    pdf_bytes = gerar_pdf_relatorio_medidas_bytes(
        razao_social=empresa,
        data_visita=data_visita,
        responsavel_avaliacao=resp_aval,
        medidas=medidas_finais,
        consideracoes_finais=consideracoes,
    )
    nome_arquivo_pdf = f"Relatorio_Medidas_Seguranca_{chk_id}_{_slug_arquivo(empresa)}.pdf"

    if pode_editar:
        ca1, ca2, ca3 = st.columns([1.6, 1.4, 1.3])
    else:
        ca1 = st.container()
        ca2 = None
        ca3 = None

    with ca1:
        st.download_button(
            "📄 Baixar Relatório em PDF",
            data=pdf_bytes,
            file_name=nome_arquivo_pdf,
            mime="application/pdf",
            type="primary",
            width="stretch",
            key=f"{prefixo}_btn_dl_pdf",
        )
    if ca2 is not None:
        with ca2:
            if st.button("💾 Salvar Ajustes do Relatório", width="stretch", key=f"{prefixo}_btn_salvar_rel"):
                payload = {
                    "responsavel_avaliacao": resp_aval.strip() or "Equipe SegSerra",
                    "medidas": medidas_finais,
                    "consideracoes_finais": consideracoes.strip(),
                }
                conn = conectar_db()
                conn.execute(
                    "UPDATE checklists_visita SET relatorio_medidas_json = ? WHERE id = ?",
                    (json.dumps(payload, ensure_ascii=False), chk_id),
                )
                conn.commit()
                conn.close()
                st.toast("✅ Ajustes do relatório salvos com sucesso!")
                st.success("✅ Ajustes do relatório salvos!")
    if ca3 is not None:
        with ca3:
            if st.button("🔄 Recarregar do Checklist", width="stretch", key=f"{prefixo}_btn_recarregar"):
                conn = conectar_db()
                conn.execute(
                    "UPDATE checklists_visita SET relatorio_medidas_json = '' WHERE id = ?",
                    (chk_id,),
                )
                conn.commit()
                conn.close()
                _limpar_estado_prefixo(prefixo)
                st.toast("🔄 Itens recarregados diretamente do checklist.")
                st.rerun()

    st.markdown("### 👁️ Pré-visualização do Relatório")
    st.iframe(
        html_relatorio,
        height=960,
        alt="Pré-visualização do Relatório de Medidas de Segurança",
    )


def _renderizar_formulario_checklist(
    df_clientes,
    modelo_atual,
    pode_editar=True,
    pode_excluir=False,
    chk_atual=None,
):
    eh_edicao = chk_atual is not None
    chk_id = int(chk_atual["ID"]) if eh_edicao else None
    prefixo = f"chk_ed_{chk_id}" if eh_edicao else "chk_novo"
    empresa_titulo = str(chk_atual.get("Empresa") or "Cliente") if eh_edicao else ""

    abrir_modal_exclusao = False

    if eh_edicao and pode_excluir:
        col_voltar, col_rel_topo, col_del_topo, _ = st.columns(
            [1.2, 1.5, 1.2, 1.1], vertical_alignment="center"
        )
    elif eh_edicao:
        col_voltar, col_rel_topo, _ = st.columns([1.2, 1.5, 2.3], vertical_alignment="center")
        col_del_topo = None
    else:
        col_voltar, col_rel_topo, _ = st.columns([1.2, 1.9, 1.9], vertical_alignment="center")
        col_del_topo = None

    with col_voltar:
        if st.button("⬅️ Voltar para Listagem", width="stretch", key=f"{prefixo}_btn_voltar"):
            _fechar_modal_exclusao_checklist()
            _limpar_estado_prefixo(prefixo)
            st.session_state["chk_modo"] = "lista"
            st.session_state["chk_editar_id_ativo"] = None
            st.rerun()
    with col_rel_topo:
        if eh_edicao:
            if st.button("📄 Relatório de Medidas (PDF)", width="stretch", key=f"{prefixo}_btn_rel_topo"):
                _fechar_modal_exclusao_checklist()
                _limpar_estado_prefixo(f"chk_rel_{chk_id}")
                st.session_state["chk_modo"] = "relatorio"
                st.session_state["chk_editar_id_ativo"] = chk_id
                st.rerun()
        else:
            st.button(
                "📄 Relatório de Medidas (salve para emitir)",
                width="stretch",
                disabled=True,
                key=f"{prefixo}_btn_rel_topo_dis",
                help="Salve o checklist primeiro para gerar e baixar o Relatório de Medidas de Segurança em PDF.",
            )
    if col_del_topo is not None:
        with col_del_topo:
            if st.button("🗑️ Excluir Checklist", width="stretch", key=f"{prefixo}_btn_pedir_del_topo"):
                abrir_modal_exclusao = True

    if eh_edicao:
        st.subheader(f"✏️ Checklist #{chk_id} — {empresa_titulo}")
    else:
        st.subheader("📝 Novo Checklist de Visita Técnica")

    if not eh_edicao and df_clientes.empty:
        st.warning("Cadastre pelo menos uma empresa na aba de Clientes antes de preencher o checklist.")
        return

    if eh_edicao and not pode_editar:
        st.info("Seu perfil possui permissão apenas de visualização para checklists já emitidos.")

    opcoes_cli = {
        f"{r['razao_social']} | CNPJ: {formatar_cnpj(r['cnpj'])} ({r['cidade'] or '-'}/{r['uf'] or '-'})": dict(r)
        for _, r in df_clientes.iterrows()
    }

    cli_lbl_ini = next(iter(opcoes_cli.keys()), None)
    if eh_edicao:
        cid_chk = chk_atual.get("cliente_id")
        encontrado = None
        for k_cli, info_cli in opcoes_cli.items():
            if cid_chk is not None and int(info_cli["id"]) == int(cid_chk):
                encontrado = k_cli
                break
        if encontrado is None:
            fb_lbl = f"{chk_atual.get('Empresa') or 'Cliente'}"
            opcoes_cli[fb_lbl] = {"id": cid_chk, "razao_social": chk_atual.get("Empresa") or "Cliente"}
            encontrado = fb_lbl
        cli_lbl_ini = encontrado

    chaves_cli = list(opcoes_cli.keys())
    cli_key = f"{prefixo}_cli"
    if cli_key not in st.session_state or st.session_state[cli_key] not in chaves_cli:
        st.session_state[cli_key] = cli_lbl_ini

    dt_key = f"{prefixo}_data"
    hde_key = f"{prefixo}_hora_de"
    hate_key = f"{prefixo}_hora_ate"
    resp_key = f"{prefixo}_resp"
    acomp_key = f"{prefixo}_acomp"
    obs_gerais_key = f"{prefixo}_obs_gerais"

    resp_padrao = st.session_state.get("nome_usuario") or st.session_state.get("usuario_atual") or "Administrador"
    if eh_edicao:
        st.session_state.setdefault(dt_key, converter_str_data(chk_atual.get("Data")) or date.today())
        st.session_state.setdefault(hde_key, converter_str_hora(chk_atual.get("De"), time(9, 0)))
        st.session_state.setdefault(hate_key, converter_str_hora(chk_atual.get("Até"), time(10, 30)))
        st.session_state.setdefault(resp_key, str(chk_atual.get("Responsável Técnico") or resp_padrao))
        st.session_state.setdefault(acomp_key, str(chk_atual.get("Acompanhantes") or ""))
        st.session_state.setdefault(obs_gerais_key, str(chk_atual.get("Observações") or ""))
    else:
        st.session_state.setdefault(dt_key, date.today())
        st.session_state.setdefault(hde_key, time(9, 0))
        st.session_state.setdefault(hate_key, time(10, 30))
        st.session_state.setdefault(resp_key, resp_padrao)
        st.session_state.setdefault(acomp_key, "")
        st.session_state.setdefault(obs_gerais_key, "")

    respostas_salvas = {}
    obs_grupos_salvas = {}
    ncs_salvas = []
    if eh_edicao:
        try:
            respostas_salvas = json.loads(chk_atual.get("respostas_json") or "{}")
        except Exception:
            respostas_salvas = {}
        try:
            obs_grupos_salvas = json.loads(chk_atual.get("obs_grupos_json") or "{}")
        except Exception:
            obs_grupos_salvas = {}
        try:
            ncs_salvas = json.loads(chk_atual.get("nao_conformidades_json") or "[]")
        except Exception:
            ncs_salvas = []

    grupos_key = f"{prefixo}_grupos_ativo"
    if grupos_key not in st.session_state:
        st.session_state[grupos_key] = _resolver_grupos_checklist(chk_atual, modelo_atual, respostas_salvas)
    grupos_exec = st.session_state[grupos_key]

    with st.container(border=True):
        c1, c2 = st.columns([2.5, 1.2])
        with c1:
            cli_lbl = st.selectbox("Empresa / Cliente *", chaves_cli, key=cli_key, disabled=not pode_editar)
        with c2:
            dt_visita = st.date_input("Data da Visita *", key=dt_key, format="DD/MM/YYYY", disabled=not pode_editar)

        h1, h2, h3 = st.columns([1.0, 1.0, 2.2])
        with h1:
            hora_de = st.time_input("Horário - De *", step=timedelta(minutes=15), key=hde_key, disabled=not pode_editar)
        with h2:
            hora_ate = st.time_input("Horário - Até *", step=timedelta(minutes=15), key=hate_key, disabled=not pode_editar)
        with h3:
            responsavel_tec = st.text_input("Responsável Técnico *", key=resp_key, disabled=not pode_editar)

        horario_ok, msg_horario = _validar_intervalo_horario(hora_de, hora_ate)
        if not horario_ok:
            st.error(f"⛔ {msg_horario}")

        pessoas_acompanhamento = st.text_input(
            "Pessoas com quem conversamos / acompanharam a visita",
            placeholder="Ex: João Silva (Gerente Industrial), Maria Souza (RH / Segurança)",
            key=acomp_key,
            disabled=not pode_editar,
        )

    # Inicializa estado das respostas antes dos contadores
    for grp in grupos_exec:
        gid = grp["id"]
        obs_k = f"{prefixo}_obsgrp_{gid}"
        st.session_state.setdefault(obs_k, str(obs_grupos_salvas.get(gid) or obs_grupos_salvas.get(grp["titulo"]) or ""))
        for perg in grp["perguntas"]:
            cod = perg["codigo"]
            rk = f"{prefixo}_resp_{perg['uid']}"
            if rk not in st.session_state:
                val_ini = respostas_salvas.get(cod)
                if eh_edicao:
                    st.session_state[rk] = val_ini if val_ini in OPCOES_RESPOSTA else None
                else:
                    st.session_state[rk] = "Não aplicável"

    st.markdown("### 📋 Itens de Verificação em Campo")
    c_leg, c_exp = st.columns([3.2, 1.3], vertical_alignment="center")
    with c_leg:
        st.caption("**Legenda:** `S · Sim` = Conforme | `N · Não` = Pendência / Não conformidade | `N.A.` = Não aplicável")
    with c_exp:
        expandir_todos = st.toggle("Expandir todos os grupos", value=False, key=f"{prefixo}_exp_todos")

    respostas_dict = {}
    obs_grupos_dict = {}

    for grp in grupos_exec:
        gid = grp["id"]
        g_sim = sum(1 for p in grp["perguntas"] if st.session_state.get(f"{prefixo}_resp_{p['uid']}") == "Sim")
        g_nao = sum(1 for p in grp["perguntas"] if st.session_state.get(f"{prefixo}_resp_{p['uid']}") == "Não")
        g_na = sum(1 for p in grp["perguntas"] if st.session_state.get(f"{prefixo}_resp_{p['uid']}") == "Não aplicável")
        qtd_itens_grp = len(grp["perguntas"])

        # Rótulo fixo no expander evita que o Streamlit recrie e recolha o grupo ao alterar respostas
        with st.expander(f"{grp['titulo']} ({qtd_itens_grp} itens)", expanded=expandir_todos):
            st.caption(f"Resumo deste grupo: ✅ {g_sim} Sim · ⚠️ {g_nao} Não · ➖ {g_na} N.A.")
            for perg in grp["perguntas"]:
                cod = perg["codigo"]
                txt = perg["texto"]
                med_pad = str(perg.get("medida_padrao") or "").strip()
                rk = f"{prefixo}_resp_{perg['uid']}"
                col_item, col_resp = st.columns([3.0, 1.8], vertical_alignment="center")
                with col_resp:
                    escolha = st.segmented_control(
                        f"Resposta {cod}",
                        OPCOES_RESPOSTA,
                        selection_mode="single",
                        format_func=lambda v: ROTULOS_RESPOSTA.get(v, v),
                        key=rk,
                        label_visibility="collapsed",
                        disabled=not pode_editar,
                    )
                    if escolha in OPCOES_RESPOSTA:
                        respostas_dict[cod] = escolha
                with col_item:
                    st.markdown(f"**{cod}** — {txt}")
                    if escolha == "Não" and med_pad:
                        st.caption(f"↳ Medida padrão no relatório: {med_pad}")

            obs_k = f"{prefixo}_obsgrp_{gid}"
            obs_g = st.text_area(
                f"Observações — {grp['titulo']}",
                key=obs_k,
                height=68,
                placeholder="Observações específicas deste grupo (opcional)...",
                disabled=not pode_editar,
            )
            if obs_g and obs_g.strip():
                obs_grupos_dict[gid] = obs_g.strip()

    qtd_sim = sum(1 for v in respostas_dict.values() if v == "Sim")
    qtd_nao = sum(1 for v in respostas_dict.values() if v == "Não")
    qtd_na = sum(1 for v in respostas_dict.values() if v == "Não aplicável")
    total_perg = sum(len(g["perguntas"]) for g in grupos_exec)
    qtd_sem_resp = max(0, total_perg - (qtd_sim + qtd_nao + qtd_na))

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("✅ Sim", qtd_sim)
    m2.metric("⚠️ Não (Pendências)", qtd_nao)
    m3.metric("➖ N.A.", qtd_na)
    m4.metric("⬜ Pendentes de Resp.", qtd_sem_resp)

    # Quadro de Observações / Não Conformidades (conforme página 3 do modelo)
    st.markdown("### 📝 Observações / Não Conformidades")
    chave_ncs = f"{prefixo}_ncs_lista"
    if chave_ncs not in st.session_state:
        if ncs_salvas:
            st.session_state[chave_ncs] = [
                {
                    "uid": uuid.uuid4().hex[:8],
                    "observacao": str(item.get("observacao") or ""),
                    "acao": str(item.get("acao") or ""),
                    "prazo": str(item.get("prazo") or ""),
                }
                for item in ncs_salvas
            ]
        else:
            st.session_state[chave_ncs] = [
                {"uid": uuid.uuid4().hex[:8], "observacao": "", "acao": "", "prazo": ""}
            ]

    ncs_lista = st.session_state[chave_ncs]
    ncs_finais = []
    nc_remover_idx = None
    for idx_nc, nc in enumerate(ncs_lista):
        nuid = nc["uid"]
        k_obs = f"{prefixo}_nc_obs_{nuid}"
        k_acao = f"{prefixo}_nc_acao_{nuid}"
        k_prazo = f"{prefixo}_nc_prazo_{nuid}"
        st.session_state.setdefault(k_obs, nc["observacao"])
        st.session_state.setdefault(k_acao, nc["acao"])
        st.session_state.setdefault(k_prazo, nc["prazo"])

        cn1, cn2, cn3, cn4 = st.columns([2.4, 2.2, 1.1, 0.45], vertical_alignment="bottom")
        with cn1:
            v_obs = st.text_input(
                f"{idx_nc + 1:02d} · Observação / Não conformidade",
                key=k_obs,
                placeholder="Descreva a não conformidade ou observação...",
                disabled=not pode_editar,
            )
        with cn2:
            v_acao = st.text_input(
                "Ação necessária",
                key=k_acao,
                placeholder="Ação corretiva recomendada...",
                disabled=not pode_editar,
            )
        with cn3:
            v_prazo = st.text_input(
                "Prazo",
                key=k_prazo,
                placeholder="Ex: 30 dias",
                disabled=not pode_editar,
            )
        with cn4:
            if pode_editar and len(ncs_lista) > 1 and st.button("✖", key=f"{prefixo}_nc_rem_{nuid}", width="stretch"):
                nc_remover_idx = idx_nc

        nc["observacao"] = v_obs
        nc["acao"] = v_acao
        nc["prazo"] = v_prazo
        if v_obs.strip() or v_acao.strip() or v_prazo.strip():
            ncs_finais.append(
                {
                    "observacao": v_obs.strip(),
                    "acao": v_acao.strip(),
                    "prazo": v_prazo.strip(),
                }
            )

    if nc_remover_idx is not None:
        ncs_lista.pop(nc_remover_idx)
        st.rerun()

    if pode_editar and st.button("➕ Adicionar Linha de Não Conformidade", key=f"{prefixo}_btn_add_nc"):
        ncs_lista.append({"uid": uuid.uuid4().hex[:8], "observacao": "", "acao": "", "prazo": ""})
        st.rerun()

    obs_gerais = st.text_area(
        "Observações Gerais / Recomendações Complementares",
        height=95,
        placeholder="Registre observações técnicas gerais, prioridades ou orientações para o cliente...",
        key=obs_gerais_key,
        disabled=not pode_editar,
    )

    st.divider()

    # Botões de ação (Salvar / Relatório de Medidas / Excluir)
    col_rel_rod = None
    if eh_edicao:
        if pode_editar and pode_excluir:
            col_save, col_rel_rod, col_del = st.columns([1.8, 1.4, 1.0])
        elif pode_editar:
            col_save, col_rel_rod = st.columns([2.0, 1.5])
            col_del = None
        elif pode_excluir:
            col_save = None
            col_rel_rod, col_del = st.columns([1.6, 1.2])
        else:
            col_save = None
            col_rel_rod = st.container()
            col_del = None
    else:
        if pode_editar:
            col_save, col_rel_rod = st.columns([2.0, 1.6])
        else:
            col_save = None
            col_rel_rod = None
        col_del = None

    if col_save is not None and pode_editar:
        with col_save:
            lbl_salvar = "💾 Salvar Alterações do Checklist" if eh_edicao else "💾 Salvar Checklist da Visita Técnica"
            if st.button(lbl_salvar, type="primary", width="stretch", key=f"{prefixo}_btn_salvar"):
                valido_hr, erro_hr = _validar_intervalo_horario(hora_de, hora_ate)
                if not valido_hr:
                    st.error(erro_hr)
                elif not responsavel_tec.strip():
                    st.error("Informe o nome do Responsável Técnico.")
                else:
                    cli_row = opcoes_cli[cli_lbl]
                    dt_ref = dt_visita or date.today()
                    snapshot_salvar = _limpar_uids_para_salvar(grupos_exec)

                    conn = conectar_db()
                    if eh_edicao:
                        conn.execute(
                            """
                            UPDATE checklists_visita
                            SET cliente_id = ?, data_visita = ?, hora_inicio = ?, hora_fim = ?,
                                responsavel_tecnico = ?, pessoas_acompanhamento = ?,
                                respostas_json = ?, obs_grupos_json = ?,
                                qtd_sim = ?, qtd_nao = ?, qtd_na = ?,
                                observacoes_gerais = ?, modelo_snapshot_json = ?,
                                nao_conformidades_json = ?, relatorio_medidas_json = ''
                            WHERE id = ?
                            """,
                            (
                                int(cli_row["id"]),
                                dt_ref.strftime("%d/%m/%Y"),
                                hora_de.strftime("%H:%M"),
                                hora_ate.strftime("%H:%M"),
                                responsavel_tec.strip(),
                                pessoas_acompanhamento.strip(),
                                json.dumps(respostas_dict, ensure_ascii=False),
                                json.dumps(obs_grupos_dict, ensure_ascii=False),
                                qtd_sim,
                                qtd_nao,
                                qtd_na,
                                obs_gerais.strip(),
                                json.dumps(snapshot_salvar, ensure_ascii=False),
                                json.dumps(ncs_finais, ensure_ascii=False),
                                chk_id,
                            ),
                        )
                        id_salvo = chk_id
                        msg_ok = (
                            f"✅ Checklist #{chk_id} ({cli_row['razao_social']}) atualizado! "
                            f"(Sim: {qtd_sim} | Não: {qtd_nao} | N.A.: {qtd_na})"
                        )
                    else:
                        cur_ins = conn.execute(
                            """
                            INSERT INTO checklists_visita (
                                cliente_id, data_visita, hora_inicio, hora_fim,
                                responsavel_tecnico, pessoas_acompanhamento,
                                respostas_json, obs_grupos_json, qtd_sim, qtd_nao,
                                qtd_na, observacoes_gerais, modelo_snapshot_json,
                                nao_conformidades_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                int(cli_row["id"]),
                                dt_ref.strftime("%d/%m/%Y"),
                                hora_de.strftime("%H:%M"),
                                hora_ate.strftime("%H:%M"),
                                responsavel_tec.strip(),
                                pessoas_acompanhamento.strip(),
                                json.dumps(respostas_dict, ensure_ascii=False),
                                json.dumps(obs_grupos_dict, ensure_ascii=False),
                                qtd_sim,
                                qtd_nao,
                                qtd_na,
                                obs_gerais.strip(),
                                json.dumps(snapshot_salvar, ensure_ascii=False),
                                json.dumps(ncs_finais, ensure_ascii=False),
                            ),
                        )
                        id_salvo = int(cur_ins.lastrowid) if cur_ins.lastrowid is not None else None
                        msg_ok = (
                            f"✅ Checklist salvo para '{cli_row['razao_social']}'! "
                            f"(Sim: {qtd_sim} | Não: {qtd_nao} | N.A.: {qtd_na})"
                        )
                    conn.commit()
                    conn.close()

                    _limpar_estado_prefixo(prefixo)
                    if id_salvo is not None:
                        _limpar_estado_prefixo(f"chk_rel_{id_salvo}")
                        st.session_state["chk_pos_salvar_relatorio"] = {
                            "id": id_salvo,
                            "empresa": str(cli_row["razao_social"]),
                            "msg": msg_ok,
                        }
                    st.session_state["chk_modo"] = "lista"
                    st.session_state["chk_editar_id_ativo"] = None
                    st.session_state["msg_sucesso_checklist"] = msg_ok
                    st.rerun()

    if col_rel_rod is not None:
        with col_rel_rod:
            if eh_edicao:
                if st.button("📄 Relatório de Medidas (PDF)", width="stretch", key=f"{prefixo}_btn_rel_rodape"):
                    _fechar_modal_exclusao_checklist()
                    _limpar_estado_prefixo(f"chk_rel_{chk_id}")
                    st.session_state["chk_modo"] = "relatorio"
                    st.session_state["chk_editar_id_ativo"] = chk_id
                    st.rerun()
            else:
                st.button(
                    "📄 Relatório de Medidas (salve para emitir)",
                    width="stretch",
                    disabled=True,
                    key=f"{prefixo}_btn_rel_rodape_dis",
                )

    if col_del is not None and pode_excluir and eh_edicao:
        with col_del:
            if st.button("🗑️ Excluir Checklist", width="stretch", key=f"{prefixo}_btn_pedir_del"):
                abrir_modal_exclusao = True

    if not eh_edicao:
        st.caption(
            "💡 Ao salvar o checklist, será oferecida a opção de abrir imediatamente o **Relatório de Medidas de Segurança** para visualização e download em PDF."
        )

    if eh_edicao and pode_excluir and abrir_modal_exclusao:
        st.session_state["chk_modal_excluir"] = {
            "id": chk_id,
            "empresa": empresa_titulo,
            "prefixo": prefixo,
        }
        _modal_confirmar_exclusao_checklist()
    elif eh_edicao and pode_excluir and st.session_state.get("chk_modal_excluir"):
        info_mod = st.session_state.get("chk_modal_excluir") or {}
        if info_mod.get("id") == chk_id:
            _modal_confirmar_exclusao_checklist()


def renderizar_tela_checklist(pode_editar=True, pode_excluir=False):
    st.title("✅ Checklist de Visita Técnica (SST)")

    if "msg_sucesso_checklist" in st.session_state:
        st.success(st.session_state.msg_sucesso_checklist)
        st.toast(st.session_state.msg_sucesso_checklist)
        del st.session_state.msg_sucesso_checklist

    st.session_state.setdefault("chk_modo", "lista")
    st.session_state.setdefault("chk_editar_id_ativo", None)

    if st.session_state["chk_modo"] == "modelo" and pode_editar:
        _renderizar_editor_modelo_checklist()
        return

    modelo_atual = obter_modelo_checklist()

    conn = conectar_db()
    df_clientes = pd.read_sql_query(
        """
        SELECT id, cnpj, razao_social, cidade, uf
        FROM clientes
        ORDER BY razao_social
        """,
        conn,
    )
    df_hist = pd.read_sql_query(
        """
        SELECT ch.id AS "ID",
               ch.cliente_id,
               ch.data_visita AS "Data",
               ch.hora_inicio AS "De",
               ch.hora_fim AS "Até",
               c.razao_social AS "Empresa",
               ch.responsavel_tecnico AS "Responsável Técnico",
               ch.pessoas_acompanhamento AS "Acompanhantes",
               ch.qtd_sim AS "Sim",
               ch.qtd_nao AS "Não (Pendências)",
               ch.qtd_na AS "N/A",
               ch.respostas_json,
               ch.obs_grupos_json,
               ch.observacoes_gerais AS "Observações",
               ch.modelo_snapshot_json,
               ch.nao_conformidades_json,
               ch.relatorio_medidas_json
        FROM checklists_visita ch
        JOIN clientes c ON ch.cliente_id = c.id
        ORDER BY ch.id DESC
        """,
        conn,
    )
    conn.close()

    if st.session_state["chk_modo"] == "nova" and pode_editar:
        _renderizar_formulario_checklist(
            df_clientes=df_clientes,
            modelo_atual=modelo_atual,
            pode_editar=pode_editar,
            pode_excluir=pode_excluir,
            chk_atual=None,
        )
        return

    if st.session_state["chk_modo"] == "relatorio" and st.session_state.get("chk_editar_id_ativo") is not None:
        id_ativo = int(st.session_state["chk_editar_id_ativo"])
        df_um = df_hist[df_hist["ID"] == id_ativo]
        if not df_um.empty:
            _renderizar_relatorio_checklist(
                chk_atual=dict(df_um.iloc[0]),
                modelo_atual=modelo_atual,
                pode_editar=pode_editar,
            )
            return
        st.session_state["chk_modo"] = "lista"
        st.session_state["chk_editar_id_ativo"] = None

    if st.session_state["chk_modo"] == "edicao" and st.session_state.get("chk_editar_id_ativo") is not None:
        id_ativo = int(st.session_state["chk_editar_id_ativo"])
        df_um = df_hist[df_hist["ID"] == id_ativo]
        if not df_um.empty:
            _renderizar_formulario_checklist(
                df_clientes=df_clientes,
                modelo_atual=modelo_atual,
                pode_editar=pode_editar,
                pode_excluir=pode_excluir,
                chk_atual=dict(df_um.iloc[0]),
            )
            return
        st.session_state["chk_modo"] = "lista"
        st.session_state["chk_editar_id_ativo"] = None

    if st.session_state.get("chk_pos_salvar_relatorio"):
        _modal_pos_salvar_relatorio_checklist()

    # --- TELA INICIAL: BOTÕES + LISTAGEM DE CHECKLISTS ---
    if pode_editar:
        col_b1, col_b2, _ = st.columns([1.4, 1.8, 2.0])
        with col_b1:
            if st.button("➕ Novo Checklist", type="primary", width="stretch", key="btn_abrir_novo_chk"):
                _limpar_estado_prefixo("chk_novo")
                st.session_state["chk_modo"] = "nova"
                st.session_state["chk_editar_id_ativo"] = None
                st.rerun()
        with col_b2:
            if st.button("⚙️ Modelo do Questionário", width="stretch", key="btn_abrir_modelo_chk"):
                _limpar_estado_prefixo("chk_mod")
                st.session_state.pop("chk_modelo_rascunho", None)
                st.session_state["chk_modo"] = "modelo"
                st.rerun()

    st.divider()
    st.subheader("📋 Checklists Emitidos")

    if df_hist.empty:
        st.info("Nenhum checklist de visita técnica emitido até o momento. Clique em **➕ Novo Checklist** para iniciar.")
        return

    st.caption("Clique na caixa de seleção à esquerda de um checklist na listagem para abrir a tela de edição/exclusão.")

    f1, f2, f3 = st.columns([2.0, 1.6, 1.3])
    with f1:
        empresas_op = ["Todas"] + sorted([e for e in df_hist["Empresa"].dropna().astype(str).unique() if e])
        emp_filtro = st.selectbox("Filtrar por Empresa", empresas_op, key="filtro_chk_empresa")
    with f2:
        resps_op = ["Todos"] + sorted([r for r in df_hist["Responsável Técnico"].dropna().astype(str).unique() if r])
        resp_filtro = st.selectbox("Filtrar por Responsável Técnico", resps_op, key="filtro_chk_resp")
    with f3:
        pend_filtro = st.selectbox(
            "Pendências ('Não')",
            ["Todos", "Com Pendências (> 0)", "Sem Pendências (0)"],
            key="filtro_chk_pend",
        )

    df_view = df_hist.copy()
    if emp_filtro != "Todas":
        df_view = df_view[df_view["Empresa"] == emp_filtro]
    if resp_filtro != "Todos":
        df_view = df_view[df_view["Responsável Técnico"] == resp_filtro]
    if pend_filtro == "Com Pendências (> 0)":
        df_view = df_view[df_view["Não (Pendências)"].fillna(0) > 0]
    elif pend_filtro == "Sem Pendências (0)":
        df_view = df_view[df_view["Não (Pendências)"].fillna(0) == 0]

    if df_view.empty:
        st.warning("Nenhum checklist encontrado com os filtros selecionados.")
        return

    df_view = df_view.reset_index(drop=True)
    df_tab_chk = df_view[
        [
            "ID",
            "Data",
            "De",
            "Até",
            "Empresa",
            "Responsável Técnico",
            "Acompanhantes",
            "Sim",
            "Não (Pendências)",
            "N/A",
            "Observações",
        ]
    ]

    evento_chk = st.dataframe(
        df_tab_chk,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="tabela_checklists_selecao",
        alt="Listagem de checklists de visita técnica emitidos",
    )
    linhas_chk = getattr(getattr(evento_chk, "selection", None), "rows", []) or []
    if linhas_chk:
        idx_chk = int(linhas_chk[0])
        if 0 <= idx_chk < len(df_view):
            id_escolhido = int(df_view.iloc[idx_chk]["ID"])
            _fechar_modal_exclusao_checklist()
            _limpar_estado_prefixo(f"chk_ed_{id_escolhido}")
            st.session_state["chk_modo"] = "edicao"
            st.session_state["chk_editar_id_ativo"] = id_escolhido
            st.rerun()
