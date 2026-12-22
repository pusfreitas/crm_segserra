import os
import io
import json
import uuid
import html
import zlib
import base64
import secrets
import unicodedata
from datetime import date
import pandas as pd
import streamlit as st
from database import (
    conectar_db,
    obter_opcoes_servicos_nomes,
    obter_servicos_cadastrados,
    obter_configuracao,
    salvar_configuracao,
)
from utils import limpar_numeros, formatar_cnpj, formatar_moeda, converter_str_data

try:
    from PIL import Image
except Exception:
    Image = None

OBSERVACOES_PADRAO_PROPOSTA = (
    "Valor da ART por conta do cliente. Valor aproximado R$ 108,43 (cento e oito reais com quarenta e três centavos)\n"
    "O serviço poderá ser realizado por integrantes da equipe da contratada e/ou por terceiros indicado pela mesma."
)
CONDICOES_PAGAMENTO_PADRAO_FALLBACK = "À vista ou boleto conforme acordo comercial."
CHAVE_CONFIG_CONDICOES_PAGAMENTO = "proposta_condicoes_pagamento_padrao"

EMPRESA_NOME_RODAPE = "SEGSERRA GESTAO EM SAUDE MEDICINA E SEGURANCA DO TRABALHO LTDA"
EMPRESA_ENDERECO_RODAPE = "Rua Cavalheiro Horácio Mônaco, 200 - 2° andar – Centro - Bento Gonçalves – RS"
EMPRESA_TELEFONE_RODAPE = "(54) 99670-7491"
EMPRESA_SITE_RODAPE = "www.segserra.com.br"
EMPRESA_EMAIL_RODAPE = "comercial@segserra.com.br"


def formatar_cnpj_exibicao(cnpj):
    return formatar_cnpj(cnpj)


def montar_texto_proposta(
    data_emissao_str,
    razao_social,
    cnpj_fmt,
    solicitante,
    contatos,
    servicos,
    valor,
    condicoes_pagamento,
    observacoes_art,
    responsavel_emissao="SegSerra SST",
):
    valor_fmt = formatar_moeda(valor)
    linhas = [
        "========================================================================",
        "PROPOSTA COMERCIAL — SEGSERRA SAÚDE E SEGURANÇA DO TRABALHO",
        "Bento Gonçalves / RS",
        "========================================================================",
        f"Data de Emissão: {data_emissao_str}",
        f"Cliente / Razão Social: {razao_social}",
        f"CNPJ: {cnpj_fmt}",
        f"Solicitante / Responsável: {solicitante}",
        f"Contatos: {contatos}",
        f"Emitido por: {responsavel_emissao}",
        "------------------------------------------------------------------------",
        "ESCOPO DE SERVIÇOS:",
        str(servicos or "").strip(),
        "------------------------------------------------------------------------",
        f"INVESTIMENTO TOTAL: {valor_fmt}",
        f"CONDIÇÕES DE PAGAMENTO: {condicoes_pagamento or 'A combinar'}",
        f"OBSERVAÇÕES / ART: {observacoes_art or 'Conforme legislação vigente.'}",
        "========================================================================",
        "Termo de Aceite: A confirmação desta proposta implica concordância com",
        "o escopo técnico, valores e condições descritos acima.",
        "========================================================================",
    ]
    return "\n".join(linhas)


def _sanitizar_texto_pdf(texto):
    """Converte texto para caracteres compatíveis com fonte padrão WinAnsi/Latin-1 do PDF."""
    s = str(texto or "")
    s = s.replace("—", "-").replace("–", "-").replace("•", "-")
    s = unicodedata.normalize("NFKC", s)
    bytes_win = s.encode("latin-1", errors="replace")
    texto_latin = bytes_win.decode("latin-1")
    return texto_latin.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _largura_texto_pdf(texto, size=9.2, bold=False):
    """Estima a largura em pontos de um texto em fonte Helvetica/Helvetica-Bold."""
    fator_bold = 1.06 if bold else 1.0
    total = 0.0
    for ch in str(texto or ""):
        if ch == " ":
            w = 0.28
        elif ch in "ilIj|!.,;:'\"`":
            w = 0.27
        elif ch in "ftJr()-/\\[]{}":
            w = 0.34
        elif ch in "mwMW":
            w = 0.86 if ch.isupper() else 0.80
        elif ch.isupper():
            w = 0.70
        elif ch.isdigit():
            w = 0.56
        else:
            w = 0.54
        total += w
    return total * float(size) * fator_bold


def _quebrar_linha_pdf_largura(texto, max_largura_pts, size=9.2, bold=False):
    """Quebra um texto em linhas respeitando a largura máxima disponível em pontos no PDF."""
    palavras = str(texto or "").split()
    if not palavras:
        return [""]
    linhas = []
    atual = ""
    for p in palavras:
        candidato = p if not atual else f"{atual} {p}"
        if not atual or _largura_texto_pdf(candidato, size=size, bold=bold) <= max_largura_pts:
            atual = candidato
        else:
            linhas.append(atual)
            atual = p
    if atual:
        linhas.append(atual)
    return linhas


def _quebrar_linha_pdf(texto, max_chars=86):
    palavras = str(texto or "").split()
    if not palavras:
        return [""]
    linhas = []
    atual = ""
    for p in palavras:
        if not atual:
            atual = p
        elif len(atual) + 1 + len(p) <= max_chars:
            atual += " " + p
        else:
            linhas.append(atual)
            atual = p
    if atual:
        linhas.append(atual)
    return linhas


def _caminho_logo_segserra():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png")


def _obter_logo_pdf_xobject(bg_rgb=(15, 47, 52), alvo_altura=240):
    caminho_logo = _caminho_logo_segserra()
    if Image is None or not os.path.exists(caminho_logo):
        return None
    try:
        with Image.open(caminho_logo) as im_raw:
            im = im_raw.convert("RGBA")
            bbox = im.getbbox()
            if bbox:
                im = im.crop(bbox)
            w_orig, h_orig = im.size
            if w_orig <= 0 or h_orig <= 0:
                return None
            escala = float(alvo_altura) / float(h_orig)
            novo_w = max(1, int(round(w_orig * escala)))
            novo_h = max(1, int(round(alvo_altura)))
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
            im = im.resize((novo_w, novo_h), resample)
            fundo = Image.new("RGB", (novo_w, novo_h), bg_rgb)
            fundo.paste(im, (0, 0), im.split()[3])
            comp = zlib.compress(fundo.tobytes(), level=6)
            return novo_w, novo_h, comp
    except Exception:
        return None


def _obter_logo_html():
    caminho_logo = _caminho_logo_segserra()
    if os.path.exists(caminho_logo):
        png_bytes = None
        if Image is not None:
            try:
                with Image.open(caminho_logo) as im_raw:
                    im = im_raw.convert("RGBA")
                    bbox = im.getbbox()
                    if bbox:
                        im = im.crop(bbox)
                    buf = io.BytesIO()
                    im.save(buf, format="PNG")
                    png_bytes = buf.getvalue()
            except Exception:
                png_bytes = None
        if png_bytes is None:
            with open(caminho_logo, "rb") as f:
                png_bytes = f.read()
        b64 = base64.b64encode(png_bytes).decode("utf-8")
        return f"""
            <div style="display:flex;align-items:center;gap:16px;">
                <img src="data:image/png;base64,{b64}" alt="SegSerra"
                     style="height:64px;width:auto;display:block;" />
                <div>
                    <div class="prop-marca-sub">Saúde e Segurança do Trabalho</div>
                </div>
            </div>
        """
    return """
        <div style="display:flex;align-items:center;gap:12px;">
            <div>
                <div class="prop-marca-nome">SegSerra</div>
                <div class="prop-marca-sub">Saúde e Segurança do Trabalho</div>
            </div>
        </div>
    """


def _normalizar_itens_layout(itens_lista, servicos_texto="", valor_total=0.0):
    normalizados = []
    for it in (itens_lista or []):
        desc = str(it.get("servico") or "").strip()
        try:
            qtd = float(it.get("quantidade") or 1.0)
        except Exception:
            qtd = 1.0
        try:
            v_unit = float(it.get("valor_unitario") or 0.0)
        except Exception:
            v_unit = 0.0
        sub_raw = it.get("subtotal") if it.get("subtotal") is not None else it.get("valor_total")
        try:
            total_item = float(sub_raw) if sub_raw is not None else round(max(0.0, qtd) * max(0.0, v_unit), 2)
        except Exception:
            total_item = round(max(0.0, qtd) * max(0.0, v_unit), 2)
        if desc or v_unit > 0 or total_item > 0:
            normalizados.append(
                {
                    "servico": desc or "Serviço SST",
                    "valor_unitario": round(max(0.0, v_unit), 2),
                    "quantidade": max(0.0, qtd),
                    "valor_total": round(max(0.0, total_item), 2),
                }
            )
    if not normalizados and (str(servicos_texto or "").strip() or float(valor_total or 0.0) > 0):
        normalizados.append(
            {
                "servico": str(servicos_texto or "Serviços SST").strip(),
                "valor_unitario": round(max(0.0, float(valor_total or 0.0)), 2),
                "quantidade": 1.0,
                "valor_total": round(max(0.0, float(valor_total or 0.0)), 2),
            }
        )
    return normalizados


def montar_html_proposta(
    data_emissao_str,
    razao_social,
    cnpj_fmt,
    solicitante,
    contatos,
    itens_servico,
    condicoes_pag,
    obs_art,
    status_proposta="Aguardando Aceite",
    data_aceite="",
    numero_proposta=None,
    valor_total_override=None,
    servicos_texto="",
):
    itens = _normalizar_itens_layout(itens_servico, servicos_texto=servicos_texto, valor_total=valor_total_override or 0.0)
    valor_total = (
        float(valor_total_override)
        if valor_total_override is not None
        else round(sum(i["valor_total"] for i in itens), 2)
    )
    valor_fmt = html.escape(formatar_moeda(valor_total))

    e_razao = html.escape(str(razao_social or ""))
    e_cnpj = html.escape(str(cnpj_fmt or ""))
    e_solicitante = html.escape(str(solicitante or "—"))
    e_contatos = html.escape(str(contatos or "—"))
    e_data = html.escape(str(data_emissao_str or ""))
    e_cond = html.escape(str(condicoes_pag or "—"))
    e_status = html.escape(str(status_proposta or "Aguardando Aceite"))
    e_obs = html.escape(str(obs_art).strip()) if obs_art and str(obs_art).strip() else ""
    logo_html = _obter_logo_html()

    tag_numero = f"Proposta Comercial #{html.escape(str(numero_proposta))}" if numero_proposta not in (None, "", "NOVA") else "Proposta Comercial"

    linhas_tabela = []
    for it in itens:
        e_srv = html.escape(it["servico"]).replace("\n", "<br>")
        e_unit = html.escape(formatar_moeda(it["valor_unitario"]))
        e_qtd = html.escape(f"{it['quantidade']:g}")
        e_tot = html.escape(formatar_moeda(it["valor_total"]))
        linhas_tabela.append(
            f"<tr>"
            f"<td>{e_srv}</td>"
            f"<td class='col-num'>{e_unit}</td>"
            f"<td class='col-qtd'>{e_qtd}</td>"
            f"<td class='col-num prop-td-total'>{e_tot}</td>"
            f"</tr>"
        )

    if not linhas_tabela:
        linhas_tabela.append(
            "<tr><td colspan='4' style='color:#64748b;text-align:center;'>Nenhum item adicionado.</td></tr>"
        )

    bloco_obs_html = ""
    if e_obs:
        bloco_obs_html = f"""
        <div class="prop-secao">
            <div class="prop-rotulo">Observações Técnicas e Legais</div>
            <div class="prop-texto-suave">{e_obs.replace(chr(10), "<br>")}</div>
        </div>
        """

    if status_proposta == "Aprovada":
        badge_cor_bg, badge_cor_txt = "#dcfce7", "#166534"
    elif status_proposta in ("Recusada", "Cancelada"):
        badge_cor_bg, badge_cor_txt = "#fee2e2", "#991b1b"
    else:
        badge_cor_bg, badge_cor_txt = "#fef9c3", "#854d0e"

    info_aceite = f" em {html.escape(str(data_aceite))}" if data_aceite else ""

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<title>Proposta Comercial - {e_razao}</title>
<style>
    @page {{
        size: A4 portrait;
        margin: 14mm;
    }}
    * {{
        box-sizing: border-box;
    }}
    body {{
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
        color: #1e293b;
        background: transparent;
        margin: 0;
        padding: 4px 2px 12px 2px;
        line-height: 1.55;
    }}
    .prop-folha {{
        background: #ffffff;
        max-width: 860px;
        margin: 0 auto;
        border-radius: 10px;
        overflow: hidden;
        box-shadow: 0 10px 30px rgba(15, 23, 42, 0.08);
        border: 1px solid #e2e8f0;
    }}
    .prop-topo {{
        background: #0f2f34;
        color: #ffffff;
        padding: 24px 32px;
        border-bottom: 4px solid #2dd2cd;
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 16px;
        flex-wrap: wrap;
    }}
    .prop-marca-nome {{
        font-size: 24px;
        font-weight: 700;
        letter-spacing: 0.4px;
        color: #ffffff;
        line-height: 1.1;
    }}
    .prop-marca-sub {{
        font-size: 11px;
        text-transform: uppercase;
        letter-spacing: 1.4px;
        color: #99f6e4;
        font-weight: 600;
    }}
    .prop-doc-meta {{
        text-align: right;
    }}
    .prop-doc-tag {{
        display: inline-block;
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 1px;
        text-transform: uppercase;
        color: #2dd2cd;
        margin-bottom: 4px;
    }}
    .prop-doc-data {{
        font-size: 13px;
        color: #e2e8f0;
    }}
    .prop-status-badge {{
        display: inline-block;
        margin-top: 6px;
        padding: 2px 10px;
        border-radius: 999px;
        font-size: 11px;
        font-weight: 700;
        background: {badge_cor_bg};
        color: {badge_cor_txt};
    }}
    .prop-corpo {{
        padding: 26px 32px;
    }}
    .prop-grade-cliente {{
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 14px 24px;
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-left: 4px solid #0f5257;
        border-radius: 8px;
        padding: 18px 20px;
        margin-bottom: 22px;
    }}
    .prop-campo-label {{
        font-size: 11px;
        text-transform: uppercase;
        letter-spacing: 0.8px;
        color: #64748b;
        font-weight: 600;
        margin-bottom: 2px;
    }}
    .prop-campo-valor {{
        font-size: 14px;
        color: #0f172a;
        font-weight: 600;
    }}
    .prop-secao {{
        margin-bottom: 22px;
    }}
    .prop-rotulo {{
        font-size: 12px;
        text-transform: uppercase;
        letter-spacing: 1px;
        color: #0f5257;
        font-weight: 700;
        padding-bottom: 6px;
        border-bottom: 1px solid #e2e8f0;
        margin-bottom: 12px;
    }}
    .prop-tabela-servicos {{
        width: 100%;
        border-collapse: collapse;
        font-size: 13.5px;
    }}
    .prop-tabela-servicos th {{
        background: #f1f5f9;
        color: #0f2f34;
        font-weight: 700;
        text-align: left;
        padding: 10px 12px;
        border-bottom: 2px solid #cbd5e1;
    }}
    .prop-tabela-servicos th.col-num,
    .prop-tabela-servicos td.col-num {{
        text-align: right;
        white-space: nowrap;
    }}
    .prop-tabela-servicos th.col-qtd,
    .prop-tabela-servicos td.col-qtd {{
        text-align: center;
        white-space: nowrap;
    }}
    .prop-tabela-servicos td {{
        padding: 10px 12px;
        border-bottom: 1px solid #e2e8f0;
        color: #1e293b;
        vertical-align: top;
    }}
    .prop-td-total {{
        font-weight: 700;
        color: #0f5257;
    }}
    .prop-destaque-comercial {{
        display: grid;
        grid-template-columns: 1fr 2fr;
        gap: 16px;
        background: #f4fbfb;
        border: 1px solid #cceeee;
        border-radius: 8px;
        padding: 18px 20px;
        margin-bottom: 22px;
        align-items: center;
    }}
    .prop-valor-numero {{
        font-size: 24px;
        font-weight: 700;
        color: #0f5257;
        margin-top: 2px;
    }}
    .prop-texto-suave {{
        font-size: 13px;
        color: #334155;
    }}
    .prop-aceite-box {{
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 16px 20px;
        margin-top: 20px;
        margin-bottom: 24px;
    }}
    .prop-aceite-titulo {{
        font-size: 12px;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.8px;
        color: #0f5257;
        margin-bottom: 6px;
    }}
    .prop-aceite-texto {{
        font-size: 12.5px;
        color: #475569;
        margin: 0;
    }}
    .prop-assinaturas {{
        display: flex;
        justify-content: space-between;
        align-items: flex-end;
        gap: 32px;
        margin-top: 24px;
        padding-top: 10px;
        flex-wrap: wrap;
    }}
    .prop-local-data {{
        font-size: 13px;
        color: #334155;
        font-weight: 500;
    }}
    .prop-linha-assinatura {{
        flex: 1;
        min-width: 240px;
        max-width: 340px;
        text-align: center;
    }}
    .prop-traco {{
        border-top: 1px solid #334155;
        margin-bottom: 6px;
        margin-top: 32px;
    }}
    .prop-assinatura-nome {{
        font-size: 13px;
        font-weight: 600;
        color: #0f172a;
    }}
    .prop-rodape {{
        background: #f1f5f9;
        border-top: 1px solid #e2e8f0;
        padding: 16px 32px;
        font-size: 11.5px;
        color: #475569;
        text-align: center;
    }}
    .prop-rodape strong {{
        color: #0f2f34;
    }}
</style>
</head>
<body>
    <div class="prop-folha">
        <div class="prop-topo">
            {logo_html}
            <div class="prop-doc-meta">
                <div class="prop-doc-tag">{tag_numero}</div>
                <div class="prop-doc-data">Emissão: <strong>{e_data}</strong></div>
                <div class="prop-status-badge">{e_status}{info_aceite}</div>
            </div>
        </div>

        <div class="prop-corpo">
            <div class="prop-grade-cliente">
                <div>
                    <div class="prop-campo-label">Cliente / Razão Social</div>
                    <div class="prop-campo-valor">{e_razao}</div>
                </div>
                <div>
                    <div class="prop-campo-label">CNPJ</div>
                    <div class="prop-campo-valor">{e_cnpj}</div>
                </div>
                <div>
                    <div class="prop-campo-label">Solicitante</div>
                    <div class="prop-campo-valor">{e_solicitante}</div>
                </div>
                <div>
                    <div class="prop-campo-label">Contatos</div>
                    <div class="prop-campo-valor">{e_contatos}</div>
                </div>
            </div>

            <div class="prop-secao">
                <div class="prop-rotulo">Escopo dos Serviços</div>
                <table class="prop-tabela-servicos">
                    <thead>
                        <tr>
                            <th>Serviço</th>
                            <th class="col-num">Valor Unitário(R$)</th>
                            <th class="col-qtd">Qtd</th>
                            <th class="col-num">Subtotal(R$)</th>
                        </tr>
                    </thead>
                    <tbody>
                        {"".join(linhas_tabela)}
                    </tbody>
                </table>
            </div>

            <div class="prop-destaque-comercial">
                <div>
                    <div class="prop-campo-label">Investimento</div>
                    <div class="prop-valor-numero">{valor_fmt}</div>
                </div>
                <div>
                    <div class="prop-campo-label">Condições de Pagamento</div>
                    <div class="prop-campo-valor" style="font-weight: 500;">{e_cond}</div>
                </div>
            </div>

            {bloco_obs_html}

            <div class="prop-aceite-box">
                <div class="prop-aceite-titulo">Aceite da Proposta Comercial</div>
                <p class="prop-aceite-texto">
                    O aceite desta Proposta Comercial implica na concordância com todos os seus termos.
                    Havendo necessidade de alteração em qualquer item após a formalização, este instrumento
                    será substituído por um novo, ficando as revisões anteriores integralmente revogadas.
                </p>
            </div>

            <div class="prop-assinaturas">
                <div class="prop-local-data">Bento Gonçalves/RS, {e_data}.</div>
                <div class="prop-linha-assinatura">
                    <div class="prop-traco"></div>
                    <div class="prop-assinatura-nome">{e_razao}</div>
                </div>
            </div>
        </div>

        <div class="prop-rodape">
            <strong>{html.escape(EMPRESA_NOME_RODAPE)}</strong><br>
            {html.escape(EMPRESA_ENDERECO_RODAPE)}<br>
            {html.escape(EMPRESA_TELEFONE_RODAPE)} &nbsp;|&nbsp; {html.escape(EMPRESA_SITE_RODAPE)} &nbsp;|&nbsp; {html.escape(EMPRESA_EMAIL_RODAPE)}
        </div>
    </div>
</body>
</html>"""


def gerar_pdf_proposta_bytes(
    numero_proposta,
    data_emissao_str,
    razao_social,
    cnpj_fmt,
    solicitante,
    contatos,
    itens_lista,
    servicos_texto,
    valor_total,
    condicoes_pagamento,
    observacoes_art,
    responsavel_emissao="SegSerra SST",
    status_proposta="Aguardando Aceite",
):
    """Gera um arquivo .pdf válido no layout padrão SegSerra com o logotipo oficial."""
    itens = _normalizar_itens_layout(itens_lista, servicos_texto=servicos_texto, valor_total=valor_total)
    total_final = float(valor_total) if valor_total is not None else round(sum(i["valor_total"] for i in itens), 2)
    logo_pdf = _obter_logo_pdf_xobject()

    paginas_cmds = []
    cmds = []

    def texto(x, y, txt, bold=False, size=10, rgb=(0.118, 0.161, 0.231)):
        fonte = "/F2" if bold else "/F1"
        r, g, b = rgb
        t = _sanitizar_texto_pdf(txt)
        cmds.append(f"{r:.3f} {g:.3f} {b:.3f} rg BT {fonte} {size} Tf {x:.1f} {y:.1f} Td ({t}) Tj ET")

    def retangulo(x, y, w, h, fill_rgb=None, stroke_rgb=None, line_w=0.8):
        if fill_rgb is not None:
            r, g, b = fill_rgb
            cmds.append(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f")
        if stroke_rgb is not None:
            r, g, b = stroke_rgb
            cmds.append(f"{line_w:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x:.1f} {y:.1f} {w:.1f} {h:.1f} re S")

    def linha(x1, y1, x2, y2, stroke_rgb=(0.886, 0.910, 0.941), line_w=0.8):
        r, g, b = stroke_rgb
        cmds.append(f"{line_w:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x1:.1f} {y1:.1f} m {x2:.1f} {y2:.1f} l S")

    def texto_centralizado(x_ini, largura, y, txt, bold=False, size=9.0, rgb=(0.118, 0.161, 0.231)):
        w_txt = _largura_texto_pdf(txt, size=size, bold=bold)
        x = x_ini + max(0.0, (largura - w_txt) / 2.0)
        texto(x, y, txt, bold=bold, size=size, rgb=rgb)

    def desenhar_cabecalho(primeira=True):
        if primeira:
            retangulo(0, 756, 595, 86, fill_rgb=(0.059, 0.184, 0.204))
            retangulo(0, 751, 595, 5, fill_rgb=(0.176, 0.824, 0.804))
            if logo_pdf is not None:
                img_w, img_h, _ = logo_pdf
                draw_h = 62.0
                draw_w = draw_h * (float(img_w) / float(img_h))
                cmds.append(f"q {draw_w:.1f} 0 0 {draw_h:.1f} 45.0 768.0 cm /Im1 Do Q")
                texto(45.0 + draw_w + 14.0, 795.0, "SAÚDE E SEGURANÇA DO TRABALHO", bold=True, size=8.0, rgb=(0.600, 0.965, 0.894))
            else:
                texto(45, 796, "SegSerra", bold=True, size=18, rgb=(1.0, 1.0, 1.0))
                texto(45, 781, "SAÚDE E SEGURANÇA DO TRABALHO", bold=True, size=7.5, rgb=(0.600, 0.965, 0.894))

            tag_num = f"PROPOSTA COMERCIAL #{numero_proposta}" if numero_proposta not in (None, "", "NOVA") else "PROPOSTA COMERCIAL"
            texto(360, 811, tag_num, bold=True, size=9, rgb=(0.176, 0.824, 0.804))
            texto(360, 795, f"Emissão: {data_emissao_str}", bold=False, size=9.5, rgb=(0.886, 0.910, 0.941))
            texto(360, 780, f"Status: {status_proposta}", bold=True, size=8.5, rgb=(0.996, 0.941, 0.541))
            return 730.0
        retangulo(0, 812, 595, 30, fill_rgb=(0.059, 0.184, 0.204))
        retangulo(0, 809, 595, 3, fill_rgb=(0.176, 0.824, 0.804))
        texto(45, 822, "SegSerra - Proposta Comercial (continuação)", bold=True, size=9.5, rgb=(1.0, 1.0, 1.0))
        return 788.0

    def desenhar_rodape():
        retangulo(0, 0, 595, 52, fill_rgb=(0.945, 0.961, 0.976))
        linha(0, 52, 595, 52, stroke_rgb=(0.886, 0.910, 0.941), line_w=0.8)
        texto_centralizado(0, 595, 36, EMPRESA_NOME_RODAPE, bold=True, size=8, rgb=(0.059, 0.184, 0.204))
        texto_centralizado(0, 595, 23, EMPRESA_ENDERECO_RODAPE, bold=False, size=7.5, rgb=(0.278, 0.333, 0.412))
        texto_centralizado(
            0,
            595,
            11,
            f"{EMPRESA_TELEFONE_RODAPE}  |  {EMPRESA_SITE_RODAPE}  |  {EMPRESA_EMAIL_RODAPE}",
            bold=False,
            size=7.5,
            rgb=(0.278, 0.333, 0.412),
        )

    def nova_pagina():
        nonlocal cmds
        desenhar_rodape()
        paginas_cmds.append("\n".join(cmds))
        cmds = []
        return desenhar_cabecalho(primeira=False)

    y = desenhar_cabecalho(primeira=True)

    # Quadro de Dados do Cliente
    l_razao = _quebrar_linha_pdf_largura(razao_social or "-", 245, size=10, bold=True)
    l_cnpj = _quebrar_linha_pdf_largura(cnpj_fmt or "-", 220, size=10, bold=True)
    l_sol = _quebrar_linha_pdf_largura(solicitante or "-", 245, size=9.5, bold=True)
    l_cont = _quebrar_linha_pdf_largura(contatos or "-", 220, size=9.5, bold=False)
    bloco1_h = max(len(l_razao), len(l_cnpj)) * 13 + 16
    bloco2_h = max(len(l_sol), len(l_cont)) * 13 + 16
    card_h = bloco1_h + bloco2_h + 18
    card_y = y - card_h

    retangulo(45, card_y, 505, card_h, fill_rgb=(0.973, 0.980, 0.988), stroke_rgb=(0.886, 0.910, 0.941))
    retangulo(45, card_y, 4, card_h, fill_rgb=(0.059, 0.322, 0.341))

    cy = y - 16
    texto(58, cy, "CLIENTE / RAZÃO SOCIAL", bold=True, size=7.5, rgb=(0.392, 0.455, 0.545))
    texto(315, cy, "CNPJ", bold=True, size=7.5, rgb=(0.392, 0.455, 0.545))
    cy -= 13
    for idx_l, lr in enumerate(l_razao):
        texto(58, cy - idx_l * 13, lr, bold=True, size=10, rgb=(0.059, 0.090, 0.165))
    for idx_l, lc in enumerate(l_cnpj):
        texto(315, cy - idx_l * 13, lc, bold=True, size=10, rgb=(0.059, 0.090, 0.165))

    cy = y - 16 - bloco1_h
    texto(58, cy, "SOLICITANTE", bold=True, size=7.5, rgb=(0.392, 0.455, 0.545))
    texto(315, cy, "CONTATOS", bold=True, size=7.5, rgb=(0.392, 0.455, 0.545))
    cy -= 13
    for idx_l, ls in enumerate(l_sol):
        texto(58, cy - idx_l * 13, ls, bold=True, size=9.5, rgb=(0.059, 0.090, 0.165))
    for idx_l, lct in enumerate(l_cont):
        texto(315, cy - idx_l * 13, lct, bold=False, size=9.5, rgb=(0.059, 0.090, 0.165))

    y = card_y - 24

    # Escopo dos Serviços (tabela 4 colunas)
    def desenhar_cabecalho_tabela(y_pos):
        texto(45, y_pos, "ESCOPO DOS SERVIÇOS", bold=True, size=9.5, rgb=(0.059, 0.322, 0.341))
        linha(45, y_pos - 5, 550, y_pos - 5, stroke_rgb=(0.886, 0.910, 0.941), line_w=0.8)
        y_hdr = y_pos - 28
        retangulo(45, y_hdr, 505, 20, fill_rgb=(0.945, 0.961, 0.976))
        linha(45, y_hdr, 550, y_hdr, stroke_rgb=(0.796, 0.835, 0.882), line_w=1.2)
        texto(52, y_hdr + 6, "Serviço", bold=True, size=9, rgb=(0.059, 0.184, 0.204))
        texto(320, y_hdr + 6, "Valor Unitário(R$)", bold=True, size=8.8, rgb=(0.059, 0.184, 0.204))
        texto(420, y_hdr + 6, "Qtd", bold=True, size=8.8, rgb=(0.059, 0.184, 0.204))
        texto(462, y_hdr + 6, "Subtotal(R$)", bold=True, size=8.8, rgb=(0.059, 0.184, 0.204))
        return y_hdr - 6

    y = desenhar_cabecalho_tabela(y)

    if not itens:
        texto(52, y - 10, "Nenhum item adicionado.", bold=False, size=9.5, rgb=(0.392, 0.455, 0.545))
        y -= 26
    else:
        for it in itens:
            linhas_srv = []
            for raw_s in str(it["servico"]).splitlines():
                linhas_srv.extend(_quebrar_linha_pdf_largura(raw_s, 260, size=9.2, bold=False))
            row_h = max(20, len(linhas_srv) * 13 + 8)
            if y - row_h < 90:
                y = nova_pagina()
                y = desenhar_cabecalho_tabela(y)
            ty = y - 10
            for idx_s, ls in enumerate(linhas_srv):
                texto(52, ty - idx_s * 13, ls, bold=False, size=9.2, rgb=(0.118, 0.161, 0.231))
            texto(320, ty, formatar_moeda(it["valor_unitario"]), bold=False, size=9.2, rgb=(0.118, 0.161, 0.231))
            texto(422, ty, f"{it['quantidade']:g}", bold=False, size=9.2, rgb=(0.118, 0.161, 0.231))
            texto(462, ty, formatar_moeda(it["valor_total"]), bold=True, size=9.2, rgb=(0.059, 0.322, 0.341))
            y -= row_h
            linha(45, y + 2, 550, y + 2, stroke_rgb=(0.886, 0.910, 0.941), line_w=0.6)

    y -= 18

    # Quadro Destaque Comercial (Investimento + Condições de Pagamento)
    l_cond = _quebrar_linha_pdf_largura(condicoes_pagamento or "A combinar", 302, size=9.5, bold=False)
    dest_h = max(54, len(l_cond) * 13 + 30)
    if y - dest_h < 90:
        y = nova_pagina()
    dest_y = y - dest_h
    retangulo(45, dest_y, 505, dest_h, fill_rgb=(0.957, 0.984, 0.984), stroke_rgb=(0.800, 0.933, 0.933))
    texto(58, y - 16, "INVESTIMENTO", bold=True, size=7.5, rgb=(0.392, 0.455, 0.545))
    texto(58, y - 38, formatar_moeda(total_final), bold=True, size=16, rgb=(0.059, 0.322, 0.341))
    texto(235, y - 16, "CONDIÇÕES DE PAGAMENTO", bold=True, size=7.5, rgb=(0.392, 0.455, 0.545))
    for idx_c, lc in enumerate(l_cond):
        texto(235, y - 31 - idx_c * 13, lc, bold=False, size=9.5, rgb=(0.059, 0.090, 0.165))
    y = dest_y - 22

    # Observações Técnicas e Legais
    if observacoes_art and str(observacoes_art).strip():
        l_obs = []
        for raw_o in str(observacoes_art).strip().splitlines():
            l_obs.extend(_quebrar_linha_pdf_largura(raw_o, 500, size=9.0, bold=False))
        if y - 40 < 90:
            y = nova_pagina()
        texto(45, y, "OBSERVAÇÕES TÉCNICAS E LEGAIS", bold=True, size=9.5, rgb=(0.059, 0.322, 0.341))
        linha(45, y - 5, 550, y - 5, stroke_rgb=(0.886, 0.910, 0.941), line_w=0.8)
        y -= 20
        for lo in l_obs:
            if y < 85:
                y = nova_pagina()
            texto(45, y, lo, bold=False, size=9.0, rgb=(0.200, 0.255, 0.333))
            y -= 13.5
        y -= 12

    # Aceite da Proposta Comercial + Assinatura
    texto_aceite = (
        "O aceite desta Proposta Comercial implica na concordância com todos os seus termos. "
        "Havendo necessidade de alteração em qualquer item após a formalização, este instrumento "
        "será substituído por um novo, ficando as revisões anteriores integralmente revogadas."
    )
    l_aceite = _quebrar_linha_pdf_largura(texto_aceite, 478, size=8.8, bold=False)
    l_ass = _quebrar_linha_pdf_largura(razao_social or "", 230, size=9.0, bold=True)
    aceite_h = len(l_aceite) * 12.5 + 30
    bloco_final_h = aceite_h + 62 + max(1, len(l_ass)) * 12
    if y - bloco_final_h < 68:
        y = nova_pagina()

    aceite_y = y - aceite_h
    retangulo(45, aceite_y, 505, aceite_h, fill_rgb=(0.973, 0.980, 0.988), stroke_rgb=(0.886, 0.910, 0.941))
    texto(58, y - 16, "ACEITE DA PROPOSTA COMERCIAL", bold=True, size=8.5, rgb=(0.059, 0.322, 0.341))
    for idx_a, la in enumerate(l_aceite):
        texto(58, y - 30 - idx_a * 12.5, la, bold=False, size=8.8, rgb=(0.278, 0.333, 0.412))

    y_sig = aceite_y - 46
    texto(45, y_sig, f"Bento Gonçalves/RS, {data_emissao_str}.", bold=False, size=9.5, rgb=(0.200, 0.255, 0.333))
    linha(320, y_sig + 8, 550, y_sig + 8, stroke_rgb=(0.200, 0.255, 0.333), line_w=0.8)
    for idx_ass, linha_ass in enumerate(l_ass):
        texto_centralizado(320, 230, y_sig - 6 - idx_ass * 12, linha_ass, bold=True, size=9.0, rgb=(0.059, 0.090, 0.165))

    desenhar_rodape()
    paginas_cmds.append("\n".join(cmds))

    # Montagem estrutural PDF 1.4
    objetos = []
    num_paginas = len(paginas_cmds)
    base_page_id = 6 if logo_pdf is not None else 5
    ids_paginas = [base_page_id + i * 2 for i in range(num_paginas)]
    kids_str = " ".join(f"{pid} 0 R" for pid in ids_paginas)

    objetos.append("<< /Type /Catalog /Pages 2 0 R >>")
    objetos.append(f"<< /Type /Pages /Kids [{kids_str}] /Count {num_paginas} >>")
    objetos.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objetos.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

    if logo_pdf is not None:
        img_w, img_h, img_comp = logo_pdf
        objetos.append(
            f"<< /Type /XObject /Subtype /Image /Width {img_w} /Height {img_h} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode "
            f"/Length {len(img_comp)} >>\nstream\n".encode("latin-1")
            + img_comp
            + b"\nendstream"
        )
        recursos_str = "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> /XObject << /Im1 5 0 R >> >>"
    else:
        recursos_str = "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >>"

    for idx, stream_str in enumerate(paginas_cmds):
        page_id = base_page_id + idx * 2
        content_id = page_id + 1
        stream_bytes = stream_str.encode("latin-1", errors="replace")
        objetos.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"{recursos_str} /Contents {content_id} 0 R >>"
        )
        objetos.append((f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1") + stream_bytes + b"\nendstream"))

    saida = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj_num, obj in enumerate(objetos, start=1):
        offsets.append(len(saida))
        saida.extend(f"{obj_num} 0 obj\n".encode("latin-1"))
        if isinstance(obj, bytes):
            saida.extend(obj)
        else:
            saida.extend(obj.encode("latin-1"))
        saida.extend(b"\nendobj\n")

    xref_pos = len(saida)
    saida.extend(f"xref\n0 {len(objetos) + 1}\n".encode("latin-1"))
    saida.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        saida.extend(f"{off:010d} 00000 n \n".encode("latin-1"))

    saida.extend(
        f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(saida)


STATUS_PROPOSTA_OPCOES = ["Aguardando Aceite", "Aprovada", "Recusada", "Cancelada"]


def _novo_item_proposta(servico, quantidade=1.0, valor_unitario=0.0, servico_catalogo=None):
    return {
        "uid": uuid.uuid4().hex[:8],
        "servico": servico,
        "servico_catalogo": servico_catalogo if servico_catalogo is not None else servico,
        "quantidade": float(quantidade),
        "valor_unitario": float(valor_unitario),
    }


def _garantir_itens_sessao(chave="itens_proposta_atual", servicos_opcoes=None):
    opcoes = servicos_opcoes or obter_opcoes_servicos_nomes(apenas_ativos=True)
    if chave not in st.session_state or not st.session_state[chave]:
        st.session_state[chave] = [
            _novo_item_proposta(opcoes[0] if opcoes else "Outros", 1.0, 0.0)
        ]
    else:
        for item in st.session_state[chave]:
            if "uid" not in item:
                item["uid"] = uuid.uuid4().hex[:8]


def _limpar_estado_formulario_proposta(prefixo, chave_itens):
    if chave_itens in st.session_state:
        del st.session_state[chave_itens]
    chaves_remover = [k for k in list(st.session_state.keys()) if str(k).startswith(f"{prefixo}_")]
    for k in chaves_remover:
        del st.session_state[k]


def _atualizar_valor_servico_item(srv_key, vu_key, precos_servicos):
    srv_escolhido = st.session_state.get(srv_key)
    if srv_escolhido in precos_servicos:
        st.session_state[vu_key] = float(precos_servicos[srv_escolhido])


def _injetar_atalho_grade_proposta(prefixo, focar_uid=None, last_uid=None):
    """Atalho Excel: seta para baixo (↓) na última linha adiciona nova linha e foca a busca do serviço."""
    pref_js = json.dumps(str(prefixo))
    focar_js = json.dumps(str(focar_uid or ""))
    last_js = json.dumps(str(last_uid or ""))
    st.iframe(
        f"""
        <script>
        (function() {{
            try {{
                var pWin = window.parent;
                var doc = pWin.document;
                var pref = {pref_js};
                var focarUid = {focar_js};
                var lastUid = {last_js};

                if (!pWin.__segserraPropGridCfg) {{
                    pWin.__segserraPropGridCfg = {{}};
                }}
                pWin.__segserraPropGridCfg[pref] = {{ lastUid: lastUid }};

                function focarCampoServico(uidAlvo) {{
                    if (!uidAlvo) return false;
                    var wrap = doc.querySelector('.st-key-' + pref + '_srv_' + uidAlvo);
                    if (!wrap) return false;
                    var inp = wrap.querySelector('input');
                    if (inp) {{
                        inp.focus();
                        inp.click();
                        return true;
                    }}
                    return false;
                }}

                if (focarUid) {{
                    if (!focarCampoServico(focarUid)) {{
                        setTimeout(function() {{ focarCampoServico(focarUid); }}, 60);
                        setTimeout(function() {{ focarCampoServico(focarUid); }}, 180);
                        setTimeout(function() {{ focarCampoServico(focarUid); }}, 320);
                    }}
                }}

                if (!pWin.__segserraPropGridKeyListener) {{
                    pWin.__segserraPropGridKeyListener = true;
                    doc.addEventListener('keydown', function(ev) {{
                        if (ev.key !== 'ArrowDown') return;
                        var t = ev.target;
                        if (!t || !t.closest) return;
                        var grid = t.closest('[class*="st-key-"][class*="_grid_itens"]');
                        if (!grid) return;

                        // Não intercepta se o menu dropdown do selectbox estiver aberto
                        if (
                            t.getAttribute('aria-expanded') === 'true' ||
                            doc.querySelector('[data-baseweb="popover"] [role="listbox"]')
                        ) {{
                            return;
                        }}

                        var clsMatch = grid.className.match(/st-key-([^\\s]+)_grid_itens/);
                        if (!clsMatch) return;
                        var prefAtivo = clsMatch[1];
                        var cfg = (pWin.__segserraPropGridCfg || {{}})[prefAtivo];
                        if (!cfg || !cfg.lastUid) return;

                        var luid = cfg.lastUid;
                        var naUltimaLinha = Boolean(
                            t.closest('.st-key-' + prefAtivo + '_srv_' + luid) ||
                            t.closest('.st-key-' + prefAtivo + '_qtd_' + luid) ||
                            t.closest('.st-key-' + prefAtivo + '_vu_' + luid) ||
                            t.closest('.st-key-' + prefAtivo + '_sub_' + luid)
                        );
                        if (!naUltimaLinha) return;

                        var btnAdd = doc.querySelector('.st-key-' + prefAtivo + '_btn_add_item button');
                        if (btnAdd) {{
                            ev.preventDefault();
                            ev.stopPropagation();
                            btnAdd.click();
                        }}
                    }}, true);
                }}
            }} catch (e) {{}}
        }})();
        </script>
        """,
        height=1,
    )


def _persistir_condicoes_pagamento_padrao(widget_key):
    novo_valor = str(st.session_state.get(widget_key) or "").strip()
    if novo_valor:
        salvar_configuracao(CHAVE_CONFIG_CONDICOES_PAGAMENTO, novo_valor)


def _fechar_modal_pdf_proposta():
    st.session_state.pop("proposta_pos_salvar_pdf", None)


@st.dialog("📄 Baixar Proposta em PDF", on_dismiss=_fechar_modal_pdf_proposta)
def _modal_confirmar_download_pdf_proposta():
    info = st.session_state.get("proposta_pos_salvar_pdf")
    if not info:
        st.rerun()
        return

    st.success(info["msg"])
    st.write(
        f"Deseja baixar a **Proposta #{info['id']}** "
        f"(**{info['razao_social'] or 'Cliente'}**) em PDF agora?"
    )

    c_sim, c_nao = st.columns([1.4, 1.0])
    with c_sim:
        if st.download_button(
            "📄 Sim, baixar PDF",
            data=info["pdf_bytes"],
            file_name=info["file_name"],
            mime="application/pdf",
            type="primary",
            width="stretch",
            key=f"btn_modal_dl_pdf_{info['id']}",
        ):
            _fechar_modal_pdf_proposta()
            st.rerun()
    with c_nao:
        if st.button("Não, agora não", width="stretch", key=f"btn_modal_fechar_pdf_{info['id']}"):
            _fechar_modal_pdf_proposta()
            st.rerun()


def renderizar_aceite_cliente_por_token(token):
    st.title("📄 Aceite de Proposta Comercial — SegSerra")
    token_limpo = str(token or "").strip()
    if len(token_limpo) < 12 or len(token_limpo) > 128:
        st.warning("Link de proposta inválido.")
        return

    conn = conectar_db()
    row = conn.execute(
        """
        SELECT p.id, p.data_emissao, p.solicitante, p.contatos, p.servicos,
               p.itens_json, p.valor_investimento, p.condicoes_pagamento,
               p.observacoes_art, p.responsavel_emissao, p.status_proposta,
               p.data_aceite, p.texto_proposta, c.razao_social, c.cnpj
        FROM propostas p
        LEFT JOIN clientes c ON c.id = p.cliente_id
        WHERE p.token_aceite = ?
        """,
        (token_limpo,),
    ).fetchone()

    if not row:
        conn.close()
        st.warning("Link de proposta não encontrado ou inválido.")
        return

    (
        pid, dt_em, solic, cont, serv_txt, itens_j, v_inv,
        cond_pag, obs_art, resp_em, status_p, dt_aceite, txt_prop, razao, cnpj
    ) = row

    st.markdown(f"**Proposta #{pid}** — **{razao or 'Cliente'}** ({formatar_cnpj(cnpj or '')})")
    st.markdown(f"**Status atual:** `{status_p}`" + (f" (Aceita em {dt_aceite})" if dt_aceite else ""))

    try:
        itens_parsed = json.loads(itens_j or "[]")
    except Exception:
        itens_parsed = []

    pdf_bytes = gerar_pdf_proposta_bytes(
        numero_proposta=pid,
        data_emissao_str=dt_em,
        razao_social=razao or "",
        cnpj_fmt=formatar_cnpj(cnpj or ""),
        solicitante=solic,
        contatos=cont,
        itens_lista=itens_parsed,
        servicos_texto=serv_txt,
        valor_total=v_inv,
        condicoes_pagamento=cond_pag,
        observacoes_art=obs_art,
        responsavel_emissao=resp_em,
        status_proposta=status_p,
    )

    st.download_button(
        "⬇️ Baixar Proposta em PDF (.pdf)",
        data=pdf_bytes,
        file_name=f"proposta_segserra_{pid}.pdf",
        mime="application/pdf",
        type="primary",
    )

    html_cliente = montar_html_proposta(
        data_emissao_str=dt_em,
        razao_social=razao or "",
        cnpj_fmt=formatar_cnpj(cnpj or ""),
        solicitante=solic,
        contatos=cont,
        itens_servico=itens_parsed,
        condicoes_pag=cond_pag,
        obs_art=obs_art,
        status_proposta=status_p,
        data_aceite=dt_aceite or "",
        numero_proposta=pid,
        valor_total_override=v_inv,
        servicos_texto=serv_txt,
    )
    st.iframe(
        html_cliente,
        width="stretch",
        height="content",
        alt="Documento da proposta comercial SegSerra",
    )

    if status_p == "Aguardando Aceite":
        if st.button("✅ Aceito os termos da proposta", type="primary"):
            hoje_str = date.today().strftime("%d/%m/%Y")
            conn.execute(
                "UPDATE propostas SET status_proposta = ?, data_aceite = ? WHERE id = ? AND status_proposta = 'Aguardando Aceite'",
                ("Aprovada", hoje_str, pid),
            )
            conn.commit()
            st.success("Proposta aprovada com sucesso! Obrigado pela parceria.")
            st.rerun()
    elif status_p == "Aprovada":
        st.success(f"✅ Esta proposta já foi aprovada{f' em {dt_aceite}' if dt_aceite else ''}.")
    else:
        st.info(f"Esta proposta encontra-se com status **{status_p}** e não está mais disponível para aceite.")
    conn.close()


def _renderizar_formulario_proposta(
    df_clientes,
    servicos_opcoes,
    precos_servicos=None,
    pode_editar=True,
    pode_excluir=False,
    prop_atual=None,
):
    precos_servicos = precos_servicos or {}
    eh_edicao = prop_atual is not None
    pid_sel = int(prop_atual["id"]) if eh_edicao else None
    prefixo = f"prop_ed_{pid_sel}" if eh_edicao else "prop_nova"
    chave_itens = f"itens_prop_ed_{pid_sel}" if eh_edicao else "itens_proposta_nova"

    rascunho_dup = None
    if not eh_edicao and st.session_state.get("prop_rascunho_duplicar"):
        rascunho_dup = st.session_state.pop("prop_rascunho_duplicar")
        st.session_state[f"{prefixo}_origem_duplicada"] = rascunho_dup.get("origem_id")

    col_voltar, col_titulo = st.columns([1.2, 3.8], vertical_alignment="center")
    with col_voltar:
        if st.button("⬅️ Voltar para Listagem", width="stretch", key=f"{prefixo}_btn_voltar"):
            _limpar_estado_formulario_proposta(prefixo, chave_itens)
            st.session_state["prop_modo"] = "lista"
            st.session_state["prop_editar_id_ativo"] = None
            st.rerun()
    with col_titulo:
        if eh_edicao:
            st.subheader(f"✏️ Proposta #{pid_sel} — {prop_atual.get('razao_social') or 'Cliente'}")
        else:
            st.subheader("📝 Emitir Nova Proposta")

    if not eh_edicao and st.session_state.get(f"{prefixo}_origem_duplicada"):
        st.info(
            f"Dados carregados a partir da **Proposta #{st.session_state[f'{prefixo}_origem_duplicada']}**. "
            "Revise os campos desejados e clique em **Salvar Proposta** para gerar a nova proposta."
        )

    if not eh_edicao and df_clientes.empty:
        st.warning("Cadastre ao menos um cliente antes de emitir uma proposta.")
        return

    mapa_clientes = {
        f"#{int(r['id'])} — {r['razao_social']} ({formatar_cnpj(r['cnpj'])})": dict(r)
        for _, r in df_clientes.iterrows()
    }

    cli_key_inicial = next(iter(mapa_clientes.keys()), None)
    alvo_cli_id = prop_atual.get("cliente_id") if eh_edicao else (rascunho_dup.get("cliente_id") if rascunho_dup else None)
    if alvo_cli_id is not None:
        encontrado = None
        for k_cli, info_cli in mapa_clientes.items():
            if int(info_cli["id"]) == int(alvo_cli_id):
                encontrado = k_cli
                break
        if encontrado is None and eh_edicao:
            fallback_label = (
                f"#{alvo_cli_id or 0} — {prop_atual.get('razao_social') or 'Cliente'} "
                f"({formatar_cnpj(prop_atual.get('cnpj') or '')})"
            )
            mapa_clientes[fallback_label] = {
                "id": alvo_cli_id,
                "razao_social": prop_atual.get("razao_social") or "",
                "cnpj": prop_atual.get("cnpj") or "",
                "responsavel_pf": prop_atual.get("solicitante") or "",
                "telefone": "",
                "email": "",
            }
            encontrado = fallback_label
        if encontrado is not None:
            cli_key_inicial = encontrado

    opcoes_clientes = list(mapa_clientes.keys())
    cli_widget_key = f"{prefixo}_cliente"
    if cli_widget_key not in st.session_state or st.session_state[cli_widget_key] not in opcoes_clientes:
        st.session_state[cli_widget_key] = cli_key_inicial

    if rascunho_dup:
        st.session_state[f"{prefixo}_solicitante"] = str(rascunho_dup.get("solicitante") or "")
        st.session_state[f"{prefixo}_contatos"] = str(rascunho_dup.get("contatos") or "")
        st.session_state[f"{prefixo}_cliente_anterior"] = st.session_state[cli_widget_key]
        st.session_state[f"{prefixo}_cond_pag"] = str(rascunho_dup.get("condicoes_pagamento") or "")
        st.session_state[f"{prefixo}_obs_art"] = str(rascunho_dup.get("observacoes_art") or "")
        itens_dup = rascunho_dup.get("itens") or []
        if itens_dup:
            st.session_state[chave_itens] = [
                _novo_item_proposta(
                    it.get("servico") or (servicos_opcoes[0] if servicos_opcoes else "Outros"),
                    float(it.get("quantidade") or 1.0),
                    float(it.get("valor_unitario") or 0.0),
                    servico_catalogo=it.get("servico_catalogo") or it.get("servico"),
                )
                for it in itens_dup
            ]

    if eh_edicao:
        status_opcoes = list(STATUS_PROPOSTA_OPCOES)
        st_inicial = str(prop_atual.get("status_proposta") or "Aguardando Aceite")
        if st_inicial not in status_opcoes:
            status_opcoes.insert(0, st_inicial)
        st_widget_key = f"{prefixo}_status"
        st.session_state.setdefault(st_widget_key, st_inicial)

        c_topo1, c_topo2 = st.columns([2.6, 1.4])
        with c_topo1:
            cli_key = st.selectbox(
                "Cliente",
                opcoes_clientes,
                key=cli_widget_key,
                disabled=not pode_editar,
            )
        with c_topo2:
            status_prop = st.selectbox(
                "Status da Proposta",
                status_opcoes,
                key=st_widget_key,
                disabled=not pode_editar,
            )
    else:
        cli_key = st.selectbox(
            "Cliente",
            opcoes_clientes,
            key=cli_widget_key,
            disabled=not pode_editar,
        )
        status_prop = "Aguardando Aceite"

    cli_info = mapa_clientes[cli_key]
    contatos_cliente = " / ".join(
        [x for x in [cli_info.get("email"), cli_info.get("telefone")] if x]
    )

    sol_key = f"{prefixo}_solicitante"
    cont_key = f"{prefixo}_contatos"
    cli_ant_key = f"{prefixo}_cliente_anterior"

    if cli_ant_key not in st.session_state:
        if eh_edicao:
            st.session_state.setdefault(sol_key, str(prop_atual.get("solicitante") or ""))
            st.session_state.setdefault(cont_key, str(prop_atual.get("contatos") or ""))
        else:
            st.session_state.setdefault(sol_key, str(cli_info.get("responsavel_pf") or ""))
            st.session_state.setdefault(cont_key, contatos_cliente)
        st.session_state[cli_ant_key] = cli_key
    elif st.session_state[cli_ant_key] != cli_key:
        st.session_state[sol_key] = str(cli_info.get("responsavel_pf") or "")
        st.session_state[cont_key] = contatos_cliente
        st.session_state[cli_ant_key] = cli_key

    dt_key = f"{prefixo}_data"
    if dt_key not in st.session_state:
        if eh_edicao:
            dt_padrao = converter_str_data(prop_atual.get("data_emissao")) or date.today()
        else:
            dt_padrao = date.today()
        st.session_state[dt_key] = dt_padrao

    c_em1, c_em2, c_em3 = st.columns([1.6, 1.6, 1.0])
    with c_em1:
        solicitante_val = st.text_input(
            "Solicitante / Responsável",
            key=sol_key,
            disabled=not pode_editar,
        )
    with c_em2:
        contatos_val = st.text_input(
            "Contatos",
            key=cont_key,
            disabled=not pode_editar,
        )
    with c_em3:
        dt_emissao_val = st.date_input(
            "Data de Emissão",
            key=dt_key,
            format="DD/MM/YYYY",
            disabled=not pode_editar,
        )

    st.markdown("**Itens / Serviços da Proposta**")

    if chave_itens not in st.session_state or not st.session_state[chave_itens]:
        if eh_edicao:
            try:
                itens_ini = json.loads(prop_atual.get("itens_json") or "[]")
            except Exception:
                itens_ini = []
            if itens_ini:
                st.session_state[chave_itens] = [
                    _novo_item_proposta(
                        it.get("servico") or (servicos_opcoes[0] if servicos_opcoes else "Outros"),
                        float(it.get("quantidade") or 1.0),
                        float(it.get("valor_unitario") or 0.0),
                        servico_catalogo=it.get("servico_catalogo") or it.get("servico"),
                    )
                    for it in itens_ini
                ]
            else:
                st.session_state[chave_itens] = [
                    _novo_item_proposta(
                        servicos_opcoes[0] if servicos_opcoes else "Outros",
                        1.0,
                        float(prop_atual.get("valor_investimento") or 0.0),
                    )
                ]
        else:
            st.session_state[chave_itens] = [
                _novo_item_proposta("", 1.0, 0.0)
            ]

    itens_lista = st.session_state[chave_itens]
    total_valor = 0.0
    linhas_desc = []
    itens_calculados = []

    st.caption(
        "Pesquise um serviço do catálogo ou digite uma descrição personalizada apenas para esta proposta. "
        "Clique em **⬇️ Nova linha** (ou pressione a tecla **↓** na última linha) para adicionar e já pesquisar o próximo item."
    )

    with st.container(key=f"{prefixo}_grid_itens", gap="xxsmall"):
        for idx, item in enumerate(itens_lista):
            if "uid" not in item:
                item["uid"] = uuid.uuid4().hex[:8]
            uid = item["uid"]

            opcoes_item = list(servicos_opcoes)
            srv_salvo = str(item.get("servico") or "").strip()
            if srv_salvo and srv_salvo not in opcoes_item:
                opcoes_item.insert(0, srv_salvo)

            srv_key = f"{prefixo}_srv_{uid}"
            qtd_key = f"{prefixo}_qtd_{uid}"
            vu_key = f"{prefixo}_vu_{uid}"
            sub_key = f"{prefixo}_sub_{uid}"

            st.session_state.setdefault(srv_key, srv_salvo if srv_salvo else None)
            val_sessao_srv = st.session_state.get(srv_key)
            if val_sessao_srv and val_sessao_srv not in opcoes_item:
                opcoes_item.insert(0, val_sessao_srv)
            st.session_state.setdefault(qtd_key, max(0.5, float(item.get("quantidade") or 1.0)))
            st.session_state.setdefault(vu_key, max(0.0, float(item.get("valor_unitario") or 0.0)))

            vis_lbl = "visible" if idx == 0 else "collapsed"
            ic1, ic2, ic3, ic4, ic5 = st.columns([4.3, 0.62, 0.82, 0.82, 0.34], vertical_alignment="bottom")
            with ic1:
                s_nome = st.selectbox(
                    "Descrição do Serviço",
                    opcoes_item,
                    index=None,
                    placeholder="Pesquise no catálogo ou digite uma descrição para esta proposta...",
                    accept_new_options=True,
                    key=srv_key,
                    on_change=_atualizar_valor_servico_item,
                    args=(srv_key, vu_key, precos_servicos),
                    label_visibility=vis_lbl,
                    disabled=not pode_editar,
                )
            with ic2:
                qtd_val = st.number_input(
                    "Qtd",
                    min_value=0.5,
                    step=1.0,
                    key=qtd_key,
                    label_visibility=vis_lbl,
                    disabled=not pode_editar,
                )
            with ic3:
                v_unit_val = st.number_input(
                    "Valor Unit.",
                    min_value=0.0,
                    step=50.0,
                    format="%.2f",
                    key=vu_key,
                    label_visibility=vis_lbl,
                    disabled=not pode_editar,
                )

            sub_val = float(qtd_val) * float(v_unit_val) if s_nome else 0.0
            total_valor += sub_val
            st.session_state[sub_key] = formatar_moeda(sub_val)

            with ic4:
                st.text_input("Subtotal", disabled=True, key=sub_key, label_visibility=vis_lbl)
            with ic5:
                if pode_editar and len(itens_lista) > 1 and st.button("✖", key=f"{prefixo}_rem_{uid}", width="stretch"):
                    itens_lista.pop(idx)
                    for k_rem in (srv_key, qtd_key, vu_key, sub_key):
                        if k_rem in st.session_state:
                            del st.session_state[k_rem]
                    st.rerun()

            s_nome_limpo = str(s_nome or "").strip()
            itens_lista[idx] = {
                "uid": uid,
                "servico": s_nome_limpo,
                "quantidade": float(qtd_val),
                "valor_unitario": float(v_unit_val),
            }
            if s_nome_limpo:
                itens_calculados.append(
                    {
                        "servico": s_nome_limpo,
                        "quantidade": float(qtd_val),
                        "valor_unitario": float(v_unit_val),
                        "subtotal": sub_val,
                    }
                )
                linhas_desc.append(
                    f"- {s_nome_limpo} | Qtd: {qtd_val:g} | Unit.: {formatar_moeda(v_unit_val)} | Total: {formatar_moeda(sub_val)}"
                )

    if pode_editar:
        c_add_row, _ = st.columns([1.2, 4.8])
        with c_add_row:
            if st.button(
                "⬇️ Nova linha",
                key=f"{prefixo}_btn_add_item",
                width="stretch",
                help="Adiciona uma nova linha de serviço e foca a busca (atalho: seta ↓ na última linha)",
            ):
                novo_it = _novo_item_proposta("", 1.0, 0.0)
                itens_lista.append(novo_it)
                st.session_state[f"{prefixo}_focar_uid"] = novo_it["uid"]
                st.rerun()

        focar_uid_pendente = st.session_state.pop(f"{prefixo}_focar_uid", None)
        last_uid_atual = itens_lista[-1]["uid"] if itens_lista else None
        _injetar_atalho_grade_proposta(prefixo, focar_uid=focar_uid_pendente, last_uid=last_uid_atual)

    st.info(f"**Investimento Total Calculado:** {formatar_moeda(total_valor)}")

    cp_key = f"{prefixo}_cond_pag"
    art_key = f"{prefixo}_obs_art"
    if cp_key not in st.session_state:
        st.session_state[cp_key] = (
            str(prop_atual.get("condicoes_pagamento") or "")
            if eh_edicao
            else obter_configuracao(CHAVE_CONFIG_CONDICOES_PAGAMENTO, CONDICOES_PAGAMENTO_PADRAO_FALLBACK)
        )
    if art_key not in st.session_state:
        st.session_state[art_key] = (
            str(prop_atual.get("observacoes_art") or "")
            if eh_edicao
            else OBSERVACOES_PADRAO_PROPOSTA
        )

    cond_pag_val = st.text_input(
        "Condições de Pagamento",
        key=cp_key,
        on_change=_persistir_condicoes_pagamento_padrao,
        args=(cp_key,),
        disabled=not pode_editar,
    )
    obs_art_val = st.text_area(
        "Observações / ART",
        key=art_key,
        height=100,
        disabled=not pode_editar,
    )

    dt_em_obj = dt_emissao_val or date.today()
    dt_em_str = dt_em_obj.strftime("%d/%m/%Y")
    razao_val = str(cli_info.get("razao_social") or "")
    cnpj_fmt_val = formatar_cnpj(cli_info.get("cnpj") or "")
    servicos_texto = (
        "\n".join(linhas_desc)
        if linhas_desc
        else (str(prop_atual.get("servicos") or "") if eh_edicao else "")
    )
    resp_emissao = (
        str(prop_atual.get("responsavel_emissao") or "SegSerra SST")
        if eh_edicao
        else (st.session_state.get("nome_usuario") or st.session_state.get("usuario_atual") or "SegSerra SST")
    )

    texto_proposta = montar_texto_proposta(
        data_emissao_str=dt_em_str,
        razao_social=razao_val,
        cnpj_fmt=cnpj_fmt_val,
        solicitante=solicitante_val,
        contatos=contatos_val,
        servicos=servicos_texto,
        valor=total_valor,
        condicoes_pagamento=cond_pag_val,
        observacoes_art=obs_art_val,
        responsavel_emissao=resp_emissao,
    )

    snapshot_atual = (
        int(cli_info["id"]) if cli_info.get("id") is not None else None,
        dt_em_str,
        solicitante_val.strip(),
        contatos_val.strip(),
        status_prop,
        cond_pag_val.strip(),
        obs_art_val.strip(),
        tuple(
            (it["servico"], round(float(it["quantidade"]), 4), round(float(it["valor_unitario"]), 2))
            for it in itens_calculados
        ),
    )
    snap_key = f"{prefixo}_snapshot_salvo"
    if eh_edicao:
        st.session_state.setdefault(snap_key, snapshot_atual)
        tem_alteracoes_nao_salvas = snapshot_atual != st.session_state[snap_key]
    else:
        tem_alteracoes_nao_salvas = True

    pdf_bytes = (
        gerar_pdf_proposta_bytes(
            numero_proposta=pid_sel,
            data_emissao_str=dt_em_str,
            razao_social=razao_val,
            cnpj_fmt=cnpj_fmt_val,
            solicitante=solicitante_val,
            contatos=contatos_val,
            itens_lista=itens_calculados,
            servicos_texto=servicos_texto,
            valor_total=total_valor,
            condicoes_pagamento=cond_pag_val,
            observacoes_art=obs_art_val,
            responsavel_emissao=resp_emissao,
            status_proposta=status_prop,
        )
        if eh_edicao
        else b""
    )

    nome_arq_pdf = f"proposta_{pid_sel}_{limpar_numeros(cnpj_fmt_val) or 'cliente'}.pdf" if eh_edicao else ""

    if eh_edicao:
        if pode_editar and pode_excluir:
            col_save, col_pdf, col_dup, col_del = st.columns([1.4, 1.4, 1.1, 0.9])
        elif pode_editar:
            col_save, col_pdf, col_dup = st.columns([1.4, 1.4, 1.1])
            col_del = None
        elif pode_excluir:
            col_save = None
            col_dup = None
            col_pdf, col_del = st.columns([1.5, 1.0])
        else:
            col_save = None
            col_dup = None
            col_del = None
            col_pdf = st.container()
    else:
        col_save = st.container()
        col_pdf = None
        col_dup = None
        col_del = None

    if col_save is not None and pode_editar:
        with col_save:
            if st.button("💾 Salvar Proposta", type="primary", width="stretch", key=f"{prefixo}_btn_salvar"):
                if not itens_calculados:
                    st.error("Selecione ou digite pelo menos um serviço antes de salvar a proposta.")
                else:
                    conn_s = conectar_db()
                    cur_s = conn_s.cursor()
                    if eh_edicao:
                        cur_s.execute(
                            """
                            UPDATE propostas
                            SET cliente_id = ?, data_emissao = ?, solicitante = ?, contatos = ?,
                                servicos = ?, itens_json = ?, valor_investimento = ?,
                                condicoes_pagamento = ?, observacoes_art = ?,
                                status_proposta = ?, texto_proposta = ?
                            WHERE id = ?
                            """,
                            (
                                int(cli_info["id"]) if cli_info.get("id") is not None else prop_atual.get("cliente_id"),
                                dt_em_str,
                                solicitante_val.strip(),
                                contatos_val.strip(),
                                servicos_texto,
                                json.dumps(itens_calculados, ensure_ascii=False),
                                float(total_valor),
                                cond_pag_val.strip(),
                                obs_art_val.strip(),
                                status_prop,
                                texto_proposta,
                                pid_sel,
                            ),
                        )
                        prop_id_salvo = pid_sel
                        msg_ok = f"✅ Proposta #{prop_id_salvo} atualizada com sucesso!"
                    else:
                        token_novo = secrets.token_urlsafe(32)
                        cur_s.execute(
                            """
                            INSERT INTO propostas (
                                cliente_id, data_emissao, solicitante, contatos,
                                servicos, itens_json, valor_investimento,
                                condicoes_pagamento, observacoes_art,
                                responsavel_emissao, status_proposta, token_aceite, texto_proposta
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                int(cli_info["id"]),
                                dt_em_str,
                                solicitante_val.strip(),
                                contatos_val.strip(),
                                servicos_texto,
                                json.dumps(itens_calculados, ensure_ascii=False),
                                float(total_valor),
                                cond_pag_val.strip(),
                                obs_art_val.strip(),
                                resp_emissao,
                                status_prop,
                                token_novo,
                                texto_proposta,
                            ),
                        )
                        prop_id_salvo = int(cur_s.lastrowid)
                        msg_ok = f"✅ Proposta #{prop_id_salvo} salva com sucesso!"
                    conn_s.commit()
                    conn_s.close()

                    cond_limpa = cond_pag_val.strip()
                    if cond_limpa and (
                        not eh_edicao or cond_limpa != str(prop_atual.get("condicoes_pagamento") or "").strip()
                    ):
                        salvar_configuracao(CHAVE_CONFIG_CONDICOES_PAGAMENTO, cond_limpa)

                    pdf_salvo_bytes = gerar_pdf_proposta_bytes(
                        numero_proposta=prop_id_salvo,
                        data_emissao_str=dt_em_str,
                        razao_social=razao_val,
                        cnpj_fmt=cnpj_fmt_val,
                        solicitante=solicitante_val.strip(),
                        contatos=contatos_val.strip(),
                        itens_lista=itens_calculados,
                        servicos_texto=servicos_texto,
                        valor_total=total_valor,
                        condicoes_pagamento=cond_pag_val.strip(),
                        observacoes_art=obs_art_val.strip(),
                        responsavel_emissao=resp_emissao,
                        status_proposta=status_prop,
                    )

                    _limpar_estado_formulario_proposta(prefixo, chave_itens)
                    st.session_state["prop_modo"] = "lista"
                    st.session_state["prop_editar_id_ativo"] = None
                    st.session_state["proposta_pos_salvar_pdf"] = {
                        "id": prop_id_salvo,
                        "razao_social": razao_val,
                        "file_name": f"proposta_{prop_id_salvo}_{limpar_numeros(cnpj_fmt_val) or 'cliente'}.pdf",
                        "pdf_bytes": pdf_salvo_bytes,
                        "msg": msg_ok,
                    }
                    st.rerun()

    if col_pdf is not None and eh_edicao:
        with col_pdf:
            st.download_button(
                "📄 Baixar Proposta (.pdf)",
                data=pdf_bytes,
                file_name=nome_arq_pdf,
                mime="application/pdf",
                width="stretch",
                disabled=tem_alteracoes_nao_salvas,
                help="Salve as alterações no sistema antes de baixar o PDF atualizado." if tem_alteracoes_nao_salvas else None,
                key=f"{prefixo}_btn_dl_pdf",
            )

    if col_dup is not None and pode_editar and eh_edicao:
        with col_dup:
            if st.button("📋 Duplicar", width="stretch", key=f"{prefixo}_btn_duplicar"):
                _limpar_estado_formulario_proposta("prop_nova", "itens_proposta_nova")
                st.session_state["prop_rascunho_duplicar"] = {
                    "origem_id": pid_sel,
                    "cliente_id": int(cli_info["id"]) if cli_info.get("id") is not None else prop_atual.get("cliente_id"),
                    "solicitante": solicitante_val.strip(),
                    "contatos": contatos_val.strip(),
                    "condicoes_pagamento": cond_pag_val.strip(),
                    "observacoes_art": obs_art_val.strip(),
                    "itens": itens_calculados,
                }
                _limpar_estado_formulario_proposta(prefixo, chave_itens)
                st.session_state["prop_modo"] = "nova"
                st.session_state["prop_editar_id_ativo"] = None
                st.rerun()

    if col_del is not None and pode_excluir and eh_edicao:
        with col_del:
            if st.button("🗑️ Excluir", width="stretch", key=f"{prefixo}_btn_del"):
                conn_d = conectar_db()
                conn_d.execute("DELETE FROM propostas WHERE id = ?", (pid_sel,))
                conn_d.commit()
                conn_d.close()
                _limpar_estado_formulario_proposta(prefixo, chave_itens)
                st.session_state["prop_modo"] = "lista"
                st.session_state["prop_editar_id_ativo"] = None
                st.session_state["msg_sucesso_proposta"] = f"🗑️ Proposta #{pid_sel} excluída!"
                st.rerun()

    st.divider()
    st.subheader("Pré-visualização da Proposta")
    html_preview = montar_html_proposta(
        data_emissao_str=dt_em_str,
        razao_social=razao_val,
        cnpj_fmt=cnpj_fmt_val,
        solicitante=solicitante_val,
        contatos=contatos_val,
        itens_servico=itens_calculados,
        condicoes_pag=cond_pag_val,
        obs_art=obs_art_val,
        status_proposta=status_prop,
        data_aceite=str(prop_atual.get("data_aceite") or "") if eh_edicao else "",
        numero_proposta=pid_sel if eh_edicao else None,
        valor_total_override=total_valor,
        servicos_texto=servicos_texto,
    )
    st.iframe(
        html_preview,
        width="stretch",
        height="content",
        alt="Pré-visualização da proposta comercial no layout padrão SegSerra",
    )


def renderizar_tela_propostas(pode_editar=True, pode_excluir=False):
    st.title("📑 Emissão e Gestão de Propostas")

    if "msg_sucesso_proposta" in st.session_state:
        st.success(st.session_state.msg_sucesso_proposta)
        st.toast(st.session_state.msg_sucesso_proposta)
        del st.session_state.msg_sucesso_proposta

    if st.session_state.get("proposta_pos_salvar_pdf"):
        _modal_confirmar_download_pdf_proposta()

    st.session_state.setdefault("prop_modo", "lista")
    st.session_state.setdefault("prop_editar_id_ativo", None)

    prop_pre_id = st.session_state.get("proposta_pre_selecionada_id")
    if prop_pre_id is not None:
        st.session_state["proposta_pre_selecionada_id"] = None
        pid_pre = int(prop_pre_id)
        _limpar_estado_formulario_proposta(f"prop_ed_{pid_pre}", f"itens_prop_ed_{pid_pre}")
        st.session_state["prop_modo"] = "edicao"
        st.session_state["prop_editar_id_ativo"] = pid_pre

    servicos_cadastrados = obter_servicos_cadastrados(apenas_ativos=False)
    precos_servicos = {s["nome"]: float(s.get("valor_padrao") or 0.0) for s in servicos_cadastrados}
    servicos_opcoes = [s["nome"] for s in servicos_cadastrados if s.get("ativo")] or obter_opcoes_servicos_nomes(apenas_ativos=True)

    conn = conectar_db()
    df_clientes = pd.read_sql_query(
        "SELECT id, cnpj, razao_social, nome_fantasia, responsavel_pf, telefone, email FROM clientes ORDER BY razao_social ASC",
        conn,
    )
    df_propostas = pd.read_sql_query(
        """
        SELECT p.*, c.razao_social, c.nome_fantasia, c.cnpj
        FROM propostas p
        LEFT JOIN clientes c ON c.id = p.cliente_id
        ORDER BY p.id DESC
        """,
        conn,
    )
    conn.close()

    if st.session_state["prop_modo"] == "nova" and pode_editar:
        _renderizar_formulario_proposta(
            df_clientes=df_clientes,
            servicos_opcoes=servicos_opcoes,
            precos_servicos=precos_servicos,
            pode_editar=pode_editar,
            pode_excluir=pode_excluir,
            prop_atual=None,
        )
        return

    if st.session_state["prop_modo"] == "edicao" and st.session_state.get("prop_editar_id_ativo") is not None:
        pid_ativo = int(st.session_state["prop_editar_id_ativo"])
        df_um = df_propostas[df_propostas["id"] == pid_ativo]
        if not df_um.empty:
            _renderizar_formulario_proposta(
                df_clientes=df_clientes,
                servicos_opcoes=servicos_opcoes,
                precos_servicos=precos_servicos,
                pode_editar=pode_editar,
                pode_excluir=pode_excluir,
                prop_atual=dict(df_um.iloc[0]),
            )
            return
        st.session_state["prop_modo"] = "lista"
        st.session_state["prop_editar_id_ativo"] = None

    if pode_editar:
        col_top_btn, _ = st.columns([1.4, 3.6])
        with col_top_btn:
            if st.button("➕ Nova Proposta", type="primary", width="stretch", key="btn_abrir_nova_proposta"):
                _limpar_estado_formulario_proposta("prop_nova", "itens_proposta_nova")
                st.session_state["prop_modo"] = "nova"
                st.session_state["prop_editar_id_ativo"] = None
                st.rerun()

    st.divider()
    st.subheader("📋 Propostas Emitidas")

    if df_propostas.empty:
        st.info("Nenhuma proposta emitida até o momento.")
        return

    st.caption("Clique na caixa de seleção à esquerda de uma proposta na listagem para abrir a tela de emissão/edição.")

    f_cli, f_st = st.columns([2.2, 1.4])
    with f_cli:
        filtro_cliente = st.text_input(
            "Filtrar por Nome do Cliente",
            placeholder="Digite a razão social ou nome fantasia...",
            key="filtro_cliente_propostas",
        )
    with f_st:
        filtro_status = st.selectbox(
            "Filtrar por Status",
            ["Todas"] + STATUS_PROPOSTA_OPCOES,
            key="filtro_status_propostas",
        )

    df_p_filt = df_propostas.copy()
    if filtro_cliente and filtro_cliente.strip():
        termo = filtro_cliente.strip().lower()
        mascara_cli = df_p_filt["razao_social"].fillna("").astype(str).str.lower().str.contains(termo, regex=False)
        if "nome_fantasia" in df_p_filt.columns:
            mascara_cli = mascara_cli | df_p_filt["nome_fantasia"].fillna("").astype(str).str.lower().str.contains(termo, regex=False)
        df_p_filt = df_p_filt[mascara_cli]

    if filtro_status != "Todas" and "status_proposta" in df_p_filt.columns:
        df_p_filt = df_p_filt[df_p_filt["status_proposta"] == filtro_status]

    if df_p_filt.empty:
        st.warning("Nenhuma proposta encontrada com os filtros selecionados.")
        return

    df_p_filt = df_p_filt.reset_index(drop=True)
    df_p_tab = df_p_filt.copy()
    df_p_tab["Valor"] = df_p_tab["valor_investimento"].apply(formatar_moeda)
    df_tabela_pronta = df_p_tab[
        ["id", "data_emissao", "razao_social", "solicitante", "Valor", "status_proposta"]
    ].rename(
        columns={
            "id": "ID",
            "data_emissao": "Emissão",
            "razao_social": "Cliente",
            "solicitante": "Solicitante",
            "status_proposta": "Status",
        }
    )

    evento = st.dataframe(
        df_tabela_pronta,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="tabela_propostas_selecao",
        alt="Listagem de propostas comerciais emitidas",
    )
    linhas_sel = getattr(getattr(evento, "selection", None), "rows", []) or []
    if linhas_sel:
        idx_linha = linhas_sel[0]
        if 0 <= idx_linha < len(df_p_filt):
            pid_escolhido = int(df_p_filt.iloc[idx_linha]["id"])
            _limpar_estado_formulario_proposta(f"prop_ed_{pid_escolhido}", f"itens_prop_ed_{pid_escolhido}")
            st.session_state["prop_modo"] = "edicao"
            st.session_state["prop_editar_id_ativo"] = pid_escolhido
            st.rerun()
