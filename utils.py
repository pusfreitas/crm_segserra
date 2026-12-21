import os
import io
import re
import html
import base64
import requests
from datetime import datetime, time, date
import streamlit as st

try:
    from PIL import Image
except Exception:
    Image = None


def limpar_numeros(texto):
    """Retorna apenas os dígitos numéricos de uma string."""
    return "".join(ch for ch in str(texto or "") if ch.isdigit())


def formatar_cep(cep):
    """Formata CEP com 8 dígitos para 00000-000."""
    nums = limpar_numeros(cep)
    if len(nums) == 8:
        return f"{nums[:5]}-{nums[5:]}"
    return str(cep or "").strip()


def formatar_cnpj(cnpj):
    """Formata CNPJ com 14 dígitos para 00.000.000/0000-00."""
    nums = limpar_numeros(cnpj)
    if len(nums) == 14:
        return f"{nums[:2]}.{nums[2:5]}.{nums[5:8]}/{nums[8:12]}-{nums[12:]}"
    return str(cnpj or "").strip()


def formatar_cpf(cpf):
    """Formata CPF com 11 dígitos para 000.000.000-00."""
    nums = limpar_numeros(cpf)
    if len(nums) == 11:
        return f"{nums[:3]}.{nums[3:6]}.{nums[6:9]}-{nums[9:]}"
    return str(cpf or "").strip()


def formatar_telefone(telefone):
    """Formata telefone com 11 dígitos como (99)99999-9999 ou 10 dígitos como (99)9999-9999."""
    nums = limpar_numeros(telefone)
    if len(nums) == 11:
        return f"({nums[:2]}){nums[2:7]}-{nums[7:]}"
    if len(nums) == 10:
        return f"({nums[:2]}){nums[2:6]}-{nums[6:]}"
    return str(telefone or "").strip()


def formatar_moeda(valor):
    try:
        val = float(valor or 0.0)
        return f"R$ {val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return "R$ 0,00"


def validar_cnpj_algoritmo(cnpj):
    cnpj = limpar_numeros(cnpj)
    if len(cnpj) != 14 or cnpj == cnpj[0] * 14:
        return False

    pesos1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma1 = sum(int(cnpj[i]) * pesos1[i] for i in range(12))
    digito1 = 0 if (soma1 % 11) < 2 else 11 - (soma1 % 11)

    pesos2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma2 = sum(int(cnpj[i]) * pesos2[i] for i in range(13))
    digito2 = 0 if (soma2 % 11) < 2 else 11 - (soma2 % 11)

    return cnpj[-2:] == f"{digito1}{digito2}"


def _formatar_codigo_cnae(codigo):
    digitos = limpar_numeros(codigo)
    if len(digitos) == 7:
        return f"{digitos[:4]}-{digitos[4]}/{digitos[5:]}"
    return str(codigo or "").strip()


def formatar_cnaes_api(dados_api):
    """Formata CNAE principal e CNAEs secundários a partir do retorno da API."""
    if not isinstance(dados_api, dict):
        return "", ""

    cnae_cod_fmt = _formatar_codigo_cnae(dados_api.get("cnae_fiscal"))
    cnae_desc = (dados_api.get("cnae_fiscal_descricao") or "").strip()
    if cnae_cod_fmt and cnae_desc:
        cnae_prin = f"{cnae_cod_fmt} - {cnae_desc}"
    elif cnae_cod_fmt:
        cnae_prin = cnae_cod_fmt
    else:
        cnae_prin = cnae_desc

    secundarios_lista = []
    for item in (dados_api.get("cnaes_secundarios") or []):
        if isinstance(item, dict):
            cod_fmt = _formatar_codigo_cnae(item.get("codigo"))
            desc = (item.get("descricao") or "").strip()
            if cod_fmt and desc:
                secundarios_lista.append(f"{cod_fmt} - {desc}")
            elif desc:
                secundarios_lista.append(desc)
            elif cod_fmt:
                secundarios_lista.append(cod_fmt)
        elif item:
            secundarios_lista.append(str(item).strip())

    return cnae_prin, "\n".join(secundarios_lista)


def consultar_cep_api(cep):
    """Consulta endereço pelo CEP (8 dígitos). Retorna (dict_endereco, erro_str)."""
    cep_limpo = limpar_numeros(cep)
    if len(cep_limpo) != 8:
        return None, "Informe um CEP válido com 8 dígitos."

    headers = {
        "User-Agent": "Mozilla/5.0 SegSerra-CRM/1.0",
        "Accept": "application/json"
    }

    try:
        resp = requests.get(f"https://viacep.com.br/ws/{cep_limpo}/json/", headers=headers, timeout=6)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and not data.get("erro"):
                return {
                    "cep": formatar_cep(cep_limpo),
                    "logradouro": (data.get("logradouro") or "").strip(),
                    "complemento": (data.get("complemento") or "").strip(),
                    "bairro": (data.get("bairro") or "").strip(),
                    "cidade": (data.get("localidade") or "").strip(),
                    "uf": (data.get("uf") or "").strip().upper(),
                }, None
    except Exception:
        pass

    try:
        resp_b = requests.get(f"https://brasilapi.com.br/api/cep/v1/{cep_limpo}", headers=headers, timeout=6)
        if resp_b.status_code == 200:
            d = resp_b.json()
            if isinstance(d, dict) and d.get("cep"):
                return {
                    "cep": formatar_cep(cep_limpo),
                    "logradouro": (d.get("street") or "").strip(),
                    "complemento": "",
                    "bairro": (d.get("neighborhood") or "").strip(),
                    "cidade": (d.get("city") or "").strip(),
                    "uf": (d.get("state") or "").strip().upper(),
                }, None
    except Exception:
        pass

    return None, "CEP não localizado automaticamente. Preencha o endereço manualmente."


def consultar_cnpj_api(cnpj):
    """Consulta dados de CNPJ via BrasilAPI com fallback para MinhaReceita."""
    cnpj_limpo = limpar_numeros(cnpj)
    if not validar_cnpj_algoritmo(cnpj_limpo):
        return None, "CNPJ inválido."

    headers_padrao = {
        "User-Agent": "Mozilla/5.0 SegSerra-CRM/1.0",
        "Accept": "application/json"
    }

    try:
        response = requests.get(
            f"https://brasilapi.com.br/api/cnpj/v1/{cnpj_limpo}",
            headers=headers_padrao,
            timeout=10
        )
        if response.status_code == 200:
            return response.json(), None
        elif response.status_code == 404:
            return None, "CNPJ não encontrado na base da Receita Federal."
    except Exception:
        pass

    url_minha_receita = f"https://minhareceita.org/{cnpj_limpo}"
    try:
        resp_alt = requests.get(url_minha_receita, headers=headers_padrao, timeout=10)
        if resp_alt.status_code == 200:
            d = resp_alt.json()
            cnae_sec_formatados = []
            for item in (d.get("cnaes_secundarios") or []):
                if isinstance(item, dict):
                    cnae_sec_formatados.append({
                        "codigo": item.get("codigo"),
                        "descricao": item.get("descricao")
                    })

            return {
                "razao_social": d.get("razao_social", ""),
                "nome_fantasia": d.get("nome_fantasia", ""),
                "ddd_telefone_1": d.get("ddd_telefone_1", ""),
                "email": d.get("email", ""),
                "cep": d.get("cep", ""),
                "descricao_tipo_de_logradouro": "",
                "logradouro": d.get("logradouro", ""),
                "numero": d.get("numero", ""),
                "complemento": d.get("complemento", ""),
                "bairro": d.get("bairro", ""),
                "municipio": d.get("municipio", ""),
                "uf": d.get("uf", ""),
                "cnae_fiscal": d.get("cnae_fiscal"),
                "cnae_fiscal_descricao": d.get("cnae_fiscal_descricao", ""),
                "cnaes_secundarios": cnae_sec_formatados,
                "qsa": d.get("qsa", []),
            }, None
        elif resp_alt.status_code == 429:
            return None, "Limite de consultas atingido (Status 429). Aguarde cerca de 1 minuto e tente novamente."
        elif resp_alt.status_code == 404:
            return None, "CNPJ não encontrado na base da Receita Federal."
        else:
            return None, f"Erro na consulta (Status {resp_alt.status_code})."
    except Exception as e:
        return None, f"Falha ao consultar o CNPJ: {e}"


def somar_tempos_formatados(serie_tempos):
    total_minutos = 0
    for t in serie_tempos.dropna():
        match = re.search(r'(\d+)h\s*(\d+)m', str(t))
        if match:
            total_minutos += int(match.group(1)) * 60 + int(match.group(2))
    horas = total_minutos // 60
    minutos = total_minutos % 60
    return f"{horas:02d}h {minutos:02d}m"


def converter_str_data(data_str):
    try:
        return datetime.strptime(str(data_str).strip(), "%d/%m/%Y").date()
    except Exception:
        return None


def converter_str_hora(hora_str, padrao=time(10, 0)):
    try:
        return datetime.strptime(str(hora_str).strip()[:5], "%H:%M").time()
    except Exception:
        return padrao


def avaliar_status_followup(data_str):
    dt = converter_str_data(data_str)
    if not dt:
        return "SEM_DATA", "⚪ Sem retorno agendado"
    hoje = date.today()
    dias = (dt - hoje).days
    if dias < 0:
        return "ATRASADO", f"🔴 Atrasado: {data_str} ({abs(dias)}d)"
    elif dias == 0:
        return "HOJE", f"🟡 Retornar HOJE ({data_str})"
    else:
        return "FUTURO", f"🟢 Próx. Contato: {data_str} (em {dias}d)"


def aplicar_identidade_visual(menu_fixo=False):
    """Injeta o CSS oficial da SegSerra (Bree Serif + Paleta #2dd2cd) em todo o sistema."""
    css_sidebar_fixo = ""
    if menu_fixo:
        css_sidebar_fixo = """
            section[data-testid="stSidebar"] {
                min-width: 260px !important;
                max-width: 260px !important;
                transform: none !important;
            }
            [data-testid="stSidebarCollapseButton"] {
                display: none !important;
            }
        """

    st.markdown(f"""
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Bree+Serif&family=Inter:wght@400;500;600;700&display=swap');

        iframe[height="0"] {{
            display: none !important;
        }}

        h1, h2, h3 {{
            font-family: 'Bree Serif', serif !important;
            color: #0f5257 !important;
            letter-spacing: 0.3px;
        }}

        .block-container {{
            padding-top: 1.5rem !important;
            padding-bottom: 2rem !important;
        }}

        div[data-testid="stVerticalBlockBorderWrapper"] {{
            background-color: #ffffff;
            border: 1px solid #e2e8f0 !important;
            border-left: 4px solid #2dd2cd !important;
            border-radius: 10px !important;
            box-shadow: 0 4px 12px rgba(15, 82, 87, 0.05);
            padding: 0.2rem;
        }}

        div[data-testid="stMetric"] {{
            background-color: #ffffff;
            border: 1px solid #e2e8f0;
            border-top: 3px solid #2dd2cd;
            border-radius: 10px;
            padding: 12px 16px;
            box-shadow: 0 2px 6px rgba(0, 0, 0, 0.03);
        }}

        button[kind="primary"] {{
            background: linear-gradient(135deg, #2dd2cd 0%, #17b8b3 100%) !important;
            color: #06373a !important;
            font-weight: 700 !important;
            border: none !important;
            border-radius: 8px !important;
            box-shadow: 0 2px 6px rgba(45, 210, 205, 0.35);
            transition: all 0.2s ease-in-out;
        }}

        button[kind="primary"]:hover {{
            background: linear-gradient(135deg, #22bfb9 0%, #0f9692 100%) !important;
            color: #ffffff !important;
            transform: translateY(-1px);
        }}

        section[data-testid="stSidebar"] {{
            background-color: #0d2b30 !important;
            border-right: 2px solid rgba(45, 210, 205, 0.45);
        }}

        .st-key-nav_menu_crm button {{
            justify-content: flex-start !important;
            text-align: left !important;
            padding: 0.48rem 0.78rem !important;
            border-radius: 9px !important;
            font-size: 0.90rem !important;
            transition: background-color 0.16s ease, transform 0.12s ease !important;
        }}

        .st-key-nav_menu_crm button > div,
        .st-key-nav_menu_crm button > div > span {{
            justify-content: flex-start !important;
            text-align: left !important;
        }}

        .st-key-nav_menu_crm button[kind="tertiary"] {{
            color: #d8eef0 !important;
            background-color: transparent !important;
            font-weight: 500 !important;
        }}

        .st-key-nav_menu_crm button[kind="tertiary"]:hover {{
            background-color: rgba(45, 210, 205, 0.14) !important;
            color: #ffffff !important;
        }}

        .st-key-nav_menu_crm button[kind="primary"] {{
            background: linear-gradient(135deg, #2dd2cd 0%, #19bfb9 100%) !important;
            color: #063236 !important;
            font-weight: 700 !important;
            box-shadow: 0 3px 10px rgba(45, 210, 205, 0.28) !important;
        }}

        .st-key-nav_menu_crm button[kind="primary"] * {{
            color: #063236 !important;
        }}

        .st-key-btn_sair_crm button {{
            background-color: rgba(255, 255, 255, 0.06) !important;
            color: #fecaca !important;
            border: 1px solid rgba(248, 113, 113, 0.45) !important;
            border-radius: 9px !important;
            font-weight: 600 !important;
            transition: all 0.16s ease !important;
        }}

        .st-key-btn_sair_crm button * {{
            color: #fecaca !important;
        }}

        .st-key-btn_sair_crm button:hover {{
            background-color: rgba(239, 68, 68, 0.22) !important;
            border-color: rgba(248, 113, 113, 0.85) !important;
            color: #ffffff !important;
        }}

        .st-key-btn_sair_crm button:hover * {{
            color: #ffffff !important;
        }}

        {css_sidebar_fixo}
        </style>
    """, unsafe_allow_html=True)


def _carregar_logo_recortada_b64():
    caminho = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png")
    if not os.path.exists(caminho):
        return None
    if Image is not None:
        try:
            with Image.open(caminho) as im_raw:
                im = im_raw.convert("RGBA")
                bbox = im.getbbox()
                if bbox:
                    im = im.crop(bbox)
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                return base64.b64encode(buf.getvalue()).decode("utf-8")
        except Exception:
            pass
    with open(caminho, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")


def controlar_auto_ocultar_menu_lateral(menu_fixo=False, sync_seq=0):
    """Recolhe automaticamente o menu lateral quando 'Fixar menu lateral' estiver desabilitado."""
    import streamlit.components.v1 as components

    fixo_js = "true" if menu_fixo else "false"
    seq_int = int(sync_seq or 0)
    components.html(
        f"""
        <script>
        (function() {{
            try {{
                var pWin = window.parent;
                var doc = pWin.document;
                if (!pWin.__segserraSidebarCtl) {{
                    pWin.__segserraSidebarCtl = {{ menuFixo: {fixo_js}, lastSeq: -1, listenerOk: false }};
                }}
                var ctl = pWin.__segserraSidebarCtl;
                ctl.menuFixo = {fixo_js};

                function sidebarAberta() {{
                    var sb = doc.querySelector('section[data-testid="stSidebar"]');
                    return sb && sb.getAttribute('aria-expanded') === 'true';
                }}
                function btnRecolher() {{
                    return doc.querySelector(
                        '[data-testid="stSidebarCollapseButton"] button, button[data-testid="stSidebarCollapseButton"]'
                    );
                }}
                function btnExpandir() {{
                    return doc.querySelector(
                        '[data-testid="stExpandSidebarButton"] button, button[data-testid="stExpandSidebarButton"], ' +
                        '[data-testid="collapsedControl"] button, button[data-testid="collapsedControl"]'
                    );
                }}
                function aplicarEstado() {{
                    if (!ctl.menuFixo) {{
                        if (sidebarAberta()) {{
                            var bCol = btnRecolher();
                            if (bCol) bCol.click();
                        }}
                    }} else {{
                        if (!sidebarAberta()) {{
                            var bExp = btnExpandir();
                            if (bExp) bExp.click();
                        }}
                    }}
                }}

                if (ctl.lastSeq !== {seq_int}) {{
                    ctl.lastSeq = {seq_int};
                    aplicarEstado();
                    setTimeout(aplicarEstado, 90);
                    setTimeout(aplicarEstado, 240);
                }}

                if (!ctl.listenerOk) {{
                    ctl.listenerOk = true;
                    doc.addEventListener('click', function(ev) {{
                        if (pWin.__segserraSidebarCtl && !pWin.__segserraSidebarCtl.menuFixo) {{
                            var t = ev.target;
                            if (!t || !t.closest) return;
                            if (
                                t.closest('section[data-testid="stSidebar"]') ||
                                t.closest('[data-testid="stExpandSidebarButton"]') ||
                                t.closest('[data-testid="collapsedControl"]') ||
                                t.closest('[data-testid="stSidebarCollapseButton"]') ||
                                t.closest('header[data-testid="stHeader"]')
                            ) {{
                                return;
                            }}
                            if (sidebarAberta()) {{
                                var bCol = btnRecolher();
                                if (bCol) bCol.click();
                            }}
                        }}
                    }}, true);
                }}
            }} catch (e) {{}}
        }})();
        </script>
        """,
        height=0,
    )


def renderizar_logo_segserra(centralizado=True, tema_escuro=False):
    """Exibe o arquivo logo.png recortado (se existir na pasta) ou renderiza a logo oficial da SegSerra em SVG."""
    b64_logo = _carregar_logo_recortada_b64()
    if b64_logo:
        alinhamento = "center" if centralizado else "flex-start"
        cor_sub = "#99f6e4" if tema_escuro else "#64748b"
        altura = "68px" if tema_escuro else "88px"
        st.html(
            f"""
            <div style="display:flex;flex-direction:column;align-items:{alinhamento};padding:2px 0 4px 0;">
                <img src="data:image/png;base64,{b64_logo}" alt="SegSerra"
                     style="height:{altura};width:auto;display:block;" />
                <span style="font-family:'Inter',sans-serif;font-size:10px;color:{cor_sub};
                             letter-spacing:1.3px;text-transform:uppercase;margin-top:6px;font-weight:600;">
                    Gestão Comercial &amp; SST
                </span>
            </div>
            """
        )
        return

    cor_titulo = "#ffffff" if tema_escuro else "#1e293b"
    cor_sub = "#94a3b8" if tema_escuro else "#64748b"
    alinhamento = "center" if centralizado else "flex-start"

    st.markdown(f"""
        <div style="display: flex; flex-direction: column; align-items: {alinhamento}; margin-bottom: 12px;">
            <div style="display: flex; align-items: center; gap: 10px;">
                <svg width="38" height="38" viewBox="0 0 40 40" fill="none" xmlns="http://www.w3.org/2000/svg">
                    <rect x="15" y="3" width="10" height="34" rx="3.5" fill="#2dd2cd"/>
                    <rect x="3" y="15" width="34" height="10" rx="3.5" fill="#2dd2cd"/>
                    <path d="M25 15L15 25" stroke="#0d9488" stroke-width="2" stroke-opacity="0.35"/>
                </svg>
                <span style="font-family: 'Bree Serif', serif; font-size: 32px; color: {cor_titulo}; line-height: 1; font-weight: normal;">
                    SegSerra
                </span>
            </div>
            <span style="font-family: 'Inter', sans-serif; font-size: 10.5px; color: {cor_sub}; letter-spacing: 1.4px; text-transform: uppercase; margin-top: 4px; font-weight: 600;">
                saúde e segurança do trabalho
            </span>
        </div>
    """, unsafe_allow_html=True)
