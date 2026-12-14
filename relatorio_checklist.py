import base64
import html
import io
import json
import os
import unicodedata
import zlib

try:
    from PIL import Image
except Exception:
    Image = None

from database import obter_medida_padrao_por_codigo, obter_modelo_checklist

RELATORIO_EMPRESA_NOME = "SEGSERRA GESTAO EM SAUDE MEDICINA E SEGURANCA DO TRABALHO LTDA"
RELATORIO_EMPRESA_ENDERECO = "Rua Cavalheiro Horácio Mônaco, 200 - 2° andar - Centro - Bento Gonçalves - RS"
RELATORIO_EMPRESA_TELEFONE = "Fone: (54) 99670-7491"
RELATORIO_EMPRESA_EMAIL = "seguranca@segserra.com.br"

STATUS_MEDIDA_OPCOES = ["Pendente", "Em andamento", "Concluído"]

CONSIDERACOES_PADRAO = (
    "As medidas apresentadas neste relatório têm como objetivo contribuir para a adequação "
    "das condições de segurança e saúde no trabalho, reduzindo os riscos ocupacionais "
    "identificados e auxiliando a empresa no atendimento aos requisitos legais e normativos aplicáveis.\n\n"
    "Recomenda-se que as ações sejam planejadas, priorizadas e acompanhadas pela empresa, "
    "considerando a criticidade dos riscos envolvidos e os prazos necessários para implementação das adequações.\n\n"
    "A equipe SegSerra permanece à disposição para auxiliar na implementação e acompanhamento "
    "das medidas de segurança recomendadas."
)


def _caminho_logo():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png")


def _obter_logo_b64_recortado():
    caminho = _caminho_logo()
    if not os.path.exists(caminho):
        return None
    try:
        if Image is not None:
            with Image.open(caminho) as im_raw:
                im = im_raw.convert("RGBA")
                bbox = im.getbbox()
                if bbox:
                    im = im.crop(bbox)
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                return base64.b64encode(buf.getvalue()).decode("utf-8")
        with open(caminho, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")
    except Exception:
        return None


def _obter_logo_pdf_xobject(bg_rgb=(255, 255, 255), alvo_altura=220):
    caminho = _caminho_logo()
    if Image is None or not os.path.exists(caminho):
        return None
    try:
        with Image.open(caminho) as im_raw:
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


def _sanitizar_texto_pdf(texto):
    """Converte texto para caracteres compatíveis com WinAnsiEncoding (Latin-1) do PDF."""
    s = str(texto or "")
    s = (
        s.replace("—", "-")
        .replace("–", "-")
        .replace("•", "-")
        .replace("“", '"')
        .replace("”", '"')
        .replace("‘", "'")
        .replace("’", "'")
    )
    s = unicodedata.normalize("NFC", s)
    bytes_win = s.encode("latin-1", errors="replace")
    texto_latin = bytes_win.decode("latin-1")
    return texto_latin.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _largura_texto_pdf(texto, size=9.5, bold=False):
    """Estima a largura em pontos de um texto em fonte Helvetica/Helvetica-Bold."""
    fator_bold = 1.07 if bold else 1.0
    total = 0.0
    for ch in str(texto or ""):
        if ch == " ":
            w = 0.28
        elif ch in "ilIj|!.,;:'\"`":
            w = 0.28
        elif ch in "ftJr()-/\\[]{}":
            w = 0.35
        elif ch in "mwMW":
            w = 0.88 if ch.isupper() else 0.82
        elif ch.isupper():
            w = 0.72
        elif ch.isdigit():
            w = 0.57
        else:
            w = 0.56
        total += w
    return total * float(size) * fator_bold


def _quebrar_linha_pdf_largura(texto, max_largura_pts, size=9.5, bold=False):
    """Quebra texto em linhas respeitando quebras explícitas e largura máxima em pontos."""
    linhas_finais = []
    blocos = str(texto or "").splitlines() or [""]
    for bloco in blocos:
        palavras = bloco.split()
        if not palavras:
            linhas_finais.append("")
            continue
        atual = ""
        for p in palavras:
            candidato = p if not atual else f"{atual} {p}"
            if _largura_texto_pdf(candidato, size=size, bold=bold) <= max_largura_pts:
                atual = candidato
            else:
                if atual:
                    linhas_finais.append(atual)
                    atual = ""
                # Se uma única palavra excede a largura, fatia com segurança
                if _largura_texto_pdf(p, size=size, bold=bold) > max_largura_pts:
                    pedaco = ""
                    for ch in p:
                        if pedaco and _largura_texto_pdf(pedaco + ch, size=size, bold=bold) > max_largura_pts:
                            linhas_finais.append(pedaco)
                            pedaco = ch
                        else:
                            pedaco += ch
                    atual = pedaco
                else:
                    atual = p
        if atual:
            linhas_finais.append(atual)
    return linhas_finais or [""]


def formatar_data_espacada(data_str):
    """Formata '02/12/2026' como '02 / 12 / 2026' para a tabela de cabeçalho."""
    s = str(data_str or "").strip()
    if "/" in s and " / " not in s:
        partes = [p.strip() for p in s.split("/") if p.strip()]
        if len(partes) == 3:
            return " / ".join(partes)
    return s or "-"


def _extrair_sigla_grupo(titulo):
    t = str(titulo or "").strip()
    if "–" in t:
        return t.split("–", 1)[0].strip()
    if " - " in t:
        return t.split(" - ", 1)[0].strip()
    return t


def extrair_medidas_do_checklist(chk_dict, modelo_atual=None):
    """Extrai automaticamente itens marcados como 'Não', observações de grupos e não conformidades."""
    try:
        respostas = json.loads(chk_dict.get("respostas_json") or "{}")
        if not isinstance(respostas, dict):
            respostas = {}
    except Exception:
        respostas = {}

    try:
        obs_grupos = json.loads(chk_dict.get("obs_grupos_json") or "{}")
        if not isinstance(obs_grupos, dict):
            obs_grupos = {}
    except Exception:
        obs_grupos = {}

    try:
        ncs = json.loads(chk_dict.get("nao_conformidades_json") or "[]")
        if not isinstance(ncs, list):
            ncs = []
    except Exception:
        ncs = []

    modelo_ref = modelo_atual if modelo_atual is not None else obter_modelo_checklist()
    mapa_medidas_modelo = {}
    for g_ref in modelo_ref or []:
        for p_ref in g_ref.get("perguntas") or []:
            c_ref = str(p_ref.get("codigo") or "").strip()
            m_ref = str(p_ref.get("medida_padrao") or "").strip()
            if c_ref and m_ref:
                mapa_medidas_modelo[c_ref] = m_ref

    grupos = None
    raw_snap = str(chk_dict.get("modelo_snapshot_json") or "").strip()
    if raw_snap:
        try:
            parsed = json.loads(raw_snap)
            if isinstance(parsed, list) and parsed:
                grupos = parsed
        except Exception:
            grupos = None

    if not grupos:
        grupos = modelo_ref

    medidas = []
    codigos_vistos = set()
    obs_chaves_vistas = set()

    for grp in grupos or []:
        gid = str(grp.get("id") or "")
        titulo = str(grp.get("titulo") or "").strip()
        sigla = _extrair_sigla_grupo(titulo) or titulo

        for perg in grp.get("perguntas") or []:
            cod = str(perg.get("codigo") or "").strip()
            txt = str(perg.get("texto") or "").strip()
            codigos_vistos.add(cod)
            if respostas.get(cod) == "Não":
                if "medida_padrao" in perg:
                    med_pad = str(perg.get("medida_padrao") or "").strip()
                else:
                    med_pad = mapa_medidas_modelo.get(cod) or obter_medida_padrao_por_codigo(cod)

                if med_pad:
                    medida_txt = med_pad
                else:
                    medida_txt = f"{sigla} ({cod}) - {txt}" if sigla else f"{cod} - {txt}"

                medidas.append(
                    {
                        "medida": medida_txt,
                        "responsavel": "Empresa",
                        "prazo": "A definir",
                        "status": "Pendente",
                    }
                )

        # Inclui observação preenchida no grupo (mesmo se nenhuma pergunta do grupo for 'Não')
        obs_txt = ""
        if gid and str(obs_grupos.get(gid) or "").strip():
            obs_txt = str(obs_grupos.get(gid)).strip()
            obs_chaves_vistas.add(gid)
        elif titulo and str(obs_grupos.get(titulo) or "").strip():
            obs_txt = str(obs_grupos.get(titulo)).strip()
            obs_chaves_vistas.add(titulo)

        if obs_txt:
            rotulo_obs = titulo or sigla or "Grupo"
            medidas.append(
                {
                    "medida": f"Observação ({rotulo_obs}): {obs_txt}",
                    "responsavel": "Empresa",
                    "prazo": "A definir",
                    "status": "Pendente",
                }
            )

    # Preserva respostas 'Não' legadas fora do modelo atual
    for cod, resp in respostas.items():
        if str(cod) not in codigos_vistos and resp == "Não":
            med_leg = mapa_medidas_modelo.get(str(cod)) or obter_medida_padrao_por_codigo(str(cod))
            medidas.append(
                {
                    "medida": med_leg or f"Item {cod} - Pendência identificada na visita técnica.",
                    "responsavel": "Empresa",
                    "prazo": "A definir",
                    "status": "Pendente",
                }
            )

    # Preserva observações de grupo legadas fora do modelo atual
    for chave_obs, val_obs in obs_grupos.items():
        if str(chave_obs) not in obs_chaves_vistas and str(val_obs or "").strip():
            medidas.append(
                {
                    "medida": f"Observação (Grupo {chave_obs}): {str(val_obs).strip()}",
                    "responsavel": "Empresa",
                    "prazo": "A definir",
                    "status": "Pendente",
                }
            )

    # Inclui linhas preenchidas no quadro de Observações / Não Conformidades
    for nc in ncs:
        obs_nc = str(nc.get("observacao") or "").strip()
        acao_nc = str(nc.get("acao") or "").strip()
        prazo_nc = str(nc.get("prazo") or "").strip() or "A definir"
        if acao_nc and obs_nc:
            desc = f"{acao_nc} (Não conformidade: {obs_nc})"
        elif acao_nc:
            desc = acao_nc
        elif obs_nc:
            desc = obs_nc
        else:
            continue
        medidas.append(
            {
                "medida": desc,
                "responsavel": "Empresa",
                "prazo": prazo_nc,
                "status": "Pendente",
            }
        )

    return medidas


def montar_consideracoes_iniciais(obs_gerais=""):
    obs = str(obs_gerais or "").strip()
    if obs:
        return f"Observações gerais da visita:\n{obs}\n\n{CONSIDERACOES_PADRAO}"
    return CONSIDERACOES_PADRAO


def montar_html_relatorio_medidas(
    razao_social,
    data_visita,
    responsavel_avaliacao,
    medidas,
    consideracoes_finais=None,
):
    """Monta a pré-visualização HTML fiel ao modelo Relatório de Medidas de Segurança SegSerra."""
    e_emp = html.escape(str(razao_social or "Empresa"))
    e_data = html.escape(str(data_visita or "-"))
    e_data_esp = html.escape(formatar_data_espacada(data_visita))
    resp_lbl = str(responsavel_avaliacao or "").strip() or "Equipe SegSerra"
    e_resp = html.escape(resp_lbl)

    cons_txt = str(consideracoes_finais if consideracoes_finais is not None else CONSIDERACOES_PADRAO).strip()
    paragrafos_cons = [p.strip() for p in cons_txt.split("\n\n") if p.strip()]
    cons_html = "\n".join(
        f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>"
        for p in paragrafos_cons
    )

    logo_b64 = _obter_logo_b64_recortado()
    if logo_b64:
        logo_html = (
            f'<div class="rel-logo-wrap">'
            f'<img src="data:image/png;base64,{logo_b64}" alt="SegSerra" class="rel-logo-img" />'
            f'<div class="rel-logo-text">'
            f'<div class="rel-logo-sub">saúde e segurança do trabalho</div>'
            f'</div>'
            f'</div>'
        )
    else:
        logo_html = (
            '<div class="rel-logo-wrap">'
            '<div class="rel-logo-text">'
            '<div class="rel-logo-brand">SegSerra</div>'
            '<div class="rel-logo-sub">saúde e segurança do trabalho</div>'
            '</div>'
            '</div>'
        )

    medidas_validas = [m for m in (medidas or []) if str(m.get("medida") or "").strip()]
    if medidas_validas:
        linhas_html = []
        for idx, m in enumerate(medidas_validas, start=1):
            e_med = html.escape(str(m.get("medida") or "").strip()).replace("\n", "<br>")
            e_r = html.escape(str(m.get("responsavel") or "Empresa").strip() or "Empresa")
            e_p = html.escape(str(m.get("prazo") or "A definir").strip() or "A definir")
            e_s = html.escape(str(m.get("status") or "Pendente").strip() or "Pendente")
            linhas_html.append(
                f"<tr>"
                f"<td class='col-item'>{idx:02d}</td>"
                f"<td class='col-med'>{e_med}</td>"
                f"<td class='col-resp'>{e_r}</td>"
                f"<td class='col-prazo'>{e_p}</td>"
                f"<td class='col-status'>{e_s}</td>"
                f"</tr>"
            )
        corpo_tabela = "\n".join(linhas_html)
        intro_objetivo = (
            f"<p>Referente à avaliação de segurança realizada na <strong>{e_emp}</strong> em {e_data}, "
            f"foram identificados alguns itens que necessitam de adequações e ações para que a "
            f"empresa possa atender às legislações e normas de segurança vigentes.</p>"
            f"<p>A equipe SegSerra recomenda que os seguintes itens sejam atendidos:</p>"
        )
    else:
        corpo_tabela = (
            "<tr><td colspan='5' style='text-align:center;color:#475569;padding:16px;'>"
            "Nenhuma não conformidade ('Não') ou observação pendente foi registrada nesta visita técnica."
            "</td></tr>"
        )
        intro_objetivo = (
            f"<p>Referente à avaliação de segurança realizada na <strong>{e_emp}</strong> em {e_data}, "
            f"não foram identificadas não conformidades ou pendências imediatas nos itens avaliados.</p>"
        )

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<title>Relatório de Medidas de Segurança - {e_emp}</title>
<style>
    * {{ box-sizing: border-box; }}
    body {{
        margin: 0;
        padding: 18px;
        background: #eef2f6;
        font-family: 'Segoe UI', Arial, Helvetica, sans-serif;
        color: #111827;
        -webkit-font-smoothing: antialiased;
    }}
    .folha {{
        max-width: 820px;
        margin: 0 auto;
        background: #ffffff;
        border: 1px solid #d1d5db;
        border-radius: 6px;
        box-shadow: 0 8px 24px rgba(15, 23, 42, 0.08);
        padding: 36px 52px 30px 52px;
    }}
    .rel-logo-wrap {{
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 14px;
        margin-bottom: 22px;
    }}
    .rel-logo-img {{
        height: 58px;
        width: auto;
        display: block;
    }}
    .rel-logo-text {{
        text-align: left;
    }}
    .rel-logo-brand {{
        font-size: 26px;
        font-weight: 700;
        color: #26b8b3;
        line-height: 1.05;
        letter-spacing: -0.02em;
    }}
    .rel-logo-sub {{
        font-size: 12px;
        font-weight: 600;
        color: #26b8b3;
        margin-top: 2px;
    }}
    .rel-titulo {{
        text-align: center;
        font-size: 20px;
        font-weight: 800;
        letter-spacing: 0.02em;
        color: #000000;
        margin: 0 0 8px 0;
    }}
    .rel-subtitulo {{
        text-align: center;
        font-size: 14px;
        color: #1f2937;
        margin: 0 0 26px 0;
    }}
    .meta-table {{
        width: 100%;
        border-collapse: collapse;
        margin-bottom: 22px;
        font-size: 13px;
    }}
    .meta-table td {{
        border: 1px solid #bfbfbf;
        padding: 9px 11px;
        vertical-align: top;
    }}
    .meta-lbl {{
        background: #e6e6e6;
        font-weight: 700;
        width: 22%;
        color: #111827;
    }}
    .meta-val {{
        background: #ffffff;
        width: 28%;
        color: #111827;
    }}
    .sec-titulo {{
        font-size: 14px;
        font-weight: 800;
        color: #000000;
        margin: 22px 0 10px 0;
        text-transform: uppercase;
    }}
    p {{
        font-size: 13.5px;
        line-height: 1.55;
        margin: 0 0 12px 0;
        color: #111827;
    }}
    .plano-table {{
        width: 100%;
        border-collapse: collapse;
        margin: 12px 0 24px 0;
        font-size: 12.5px;
    }}
    .plano-table th {{
        background: #d9e2ec;
        border: 1px solid #94a3b8;
        padding: 9px 8px;
        font-weight: 700;
        color: #0f172a;
        text-align: center;
    }}
    .plano-table td {{
        border: 1px solid #bfbfbf;
        padding: 8px 9px;
        vertical-align: middle;
        line-height: 1.45;
    }}
    .col-item {{ width: 7%; text-align: center; font-weight: 600; }}
    .col-med {{ width: 51%; text-align: left; }}
    .col-resp {{ width: 15%; text-align: left; }}
    .col-prazo {{ width: 14%; text-align: left; }}
    .col-status {{ width: 13%; text-align: left; }}
    .divisor-fim {{
        border: none;
        border-top: 1.5px solid #111827;
        margin: 26px 0 54px 0;
    }}
    .assinatura-wrap {{
        text-align: center;
        margin-bottom: 42px;
    }}
    .assinatura-traco {{
        width: 260px;
        border-top: 1px solid #374151;
        margin: 0 auto 8px auto;
    }}
    .assinatura-lbl {{
        font-size: 12.5px;
        font-weight: 700;
        color: #111827;
    }}
    .rodape {{
        border-top: 1px solid #e5e7eb;
        padding-top: 14px;
        text-align: center;
        font-size: 11.5px;
        line-height: 1.5;
        color: #111827;
    }}
</style>
</head>
<body>
    <div class="folha">
        {logo_html}
        <h1 class="rel-titulo">RELATÓRIO DE MEDIDAS DE SEGURANÇA</h1>
        <div class="rel-subtitulo">Avaliação de Segurança – {e_emp}</div>

        <table class="meta-table">
            <tr>
                <td class="meta-lbl">Empresa</td>
                <td class="meta-val">{e_emp}</td>
                <td class="meta-lbl">Data da avaliação</td>
                <td class="meta-val">{e_data_esp}</td>
            </tr>
            <tr>
                <td class="meta-lbl">Responsável pela avaliação</td>
                <td class="meta-val">{e_resp}</td>
                <td class="meta-lbl">Documento</td>
                <td class="meta-val">Relatório de Medidas de Segurança</td>
            </tr>
        </table>

        <div class="sec-titulo">1. OBJETIVO</div>
        {intro_objetivo}

        <div class="sec-titulo">2. PLANO DE MEDIDAS DE SEGURANÇA</div>
        <table class="plano-table">
            <thead>
                <tr>
                    <th style="width:7%;">Item</th>
                    <th style="width:51%;">Medida</th>
                    <th style="width:15%;">Responsável</th>
                    <th style="width:14%;">Prazo</th>
                    <th style="width:13%;">Status</th>
                </tr>
            </thead>
            <tbody>
                {corpo_tabela}
            </tbody>
        </table>

        <div class="sec-titulo">3. CONSIDERAÇÕES FINAIS</div>
        {cons_html}

        <hr class="divisor-fim" />

        <div class="assinatura-wrap">
            <div class="assinatura-traco"></div>
            <div class="assinatura-lbl">Responsável pela avaliação – {e_resp}</div>
        </div>

        <div class="rodape">
            <strong>{html.escape(RELATORIO_EMPRESA_NOME)}</strong><br>
            {html.escape(RELATORIO_EMPRESA_ENDERECO)}<br>
            {html.escape(RELATORIO_EMPRESA_TELEFONE)}<br>
            {html.escape(RELATORIO_EMPRESA_EMAIL)}
        </div>
    </div>
</body>
</html>"""


def gerar_pdf_relatorio_medidas_bytes(
    razao_social,
    data_visita,
    responsavel_avaliacao,
    medidas,
    consideracoes_finais=None,
):
    """Gera arquivo .pdf A4 multipágina no layout oficial Relatório de Medidas de Segurança SegSerra."""
    emp_txt = str(razao_social or "Empresa").strip()
    data_txt = str(data_visita or "-").strip()
    data_esp = formatar_data_espacada(data_txt)
    resp_txt = str(responsavel_avaliacao or "").strip() or "Equipe SegSerra"
    cons_txt = str(consideracoes_finais if consideracoes_finais is not None else CONSIDERACOES_PADRAO).strip()

    medidas_validas = [m for m in (medidas or []) if str(m.get("medida") or "").strip()]
    logo_pdf = _obter_logo_pdf_xobject(bg_rgb=(255, 255, 255), alvo_altura=220)

    MARGEM_ESQ = 56.0
    MARGEM_DIR = 56.0
    LARGURA_UTIL = 595.0 - MARGEM_ESQ - MARGEM_DIR  # 483 pt
    Y_MIN_CONTEUDO = 96.0  # reserva espaço do rodapé oficial

    paginas_cmds = []
    cmds = []

    def texto(x, y, txt, bold=False, size=9.5, rgb=(0.067, 0.094, 0.153)):
        fonte = "/F2" if bold else "/F1"
        r, g, b = rgb
        t = _sanitizar_texto_pdf(txt)
        cmds.append(f"{r:.3f} {g:.3f} {b:.3f} rg BT {fonte} {size:.1f} Tf {x:.1f} {y:.1f} Td ({t}) Tj ET")

    def texto_centralizado(x_ini, largura, y, txt, bold=False, size=9.5, rgb=(0.067, 0.094, 0.153)):
        w_txt = _largura_texto_pdf(txt, size=size, bold=bold)
        x = x_ini + max(0.0, (largura - w_txt) / 2.0)
        texto(x, y, txt, bold=bold, size=size, rgb=rgb)

    def retangulo(x, y, w, h, fill_rgb=None, stroke_rgb=None, line_w=0.6):
        if fill_rgb is not None:
            r, g, b = fill_rgb
            cmds.append(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f")
        if stroke_rgb is not None:
            r, g, b = stroke_rgb
            cmds.append(f"{line_w:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x:.1f} {y:.1f} {w:.1f} {h:.1f} re S")

    def linha(x1, y1, x2, y2, stroke_rgb=(0.067, 0.094, 0.153), line_w=0.8):
        r, g, b = stroke_rgb
        cmds.append(f"{line_w:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x1:.1f} {y1:.1f} m {x2:.1f} {y2:.1f} l S")

    def desenhar_cabecalho_logo():
        """Logo SegSerra centralizado no topo de cada página (como nas páginas 1 e 2 do modelo)."""
        cor_marca = (0.149, 0.722, 0.702)
        if logo_pdf is not None:
            img_w, img_h, _ = logo_pdf
            draw_h = 52.0
            draw_w = draw_h * (float(img_w) / float(img_h))
            bloco_txt_w = _largura_texto_pdf("saúde e segurança do trabalho", size=9.5, bold=True)
            total_w = draw_w + 12.0 + bloco_txt_w
            x_ini = (595.0 - total_w) / 2.0
            cmds.append(f"q {draw_w:.1f} 0 0 {draw_h:.1f} {x_ini:.1f} 774.0 cm /Im1 Do Q")
            x_txt = x_ini + draw_w + 12.0
            texto(x_txt, 795.0, "saúde e segurança do trabalho", bold=True, size=9.5, rgb=cor_marca)
        else:
            texto_centralizado(0, 595, 800.0, "SegSerra", bold=True, size=20.0, rgb=cor_marca)
            texto_centralizado(0, 595, 786.0, "saúde e segurança do trabalho", bold=True, size=8.5, rgb=cor_marca)
        return 752.0

    def desenhar_rodape():
        texto_centralizado(0, 595, 68.0, RELATORIO_EMPRESA_NOME, bold=True, size=8.5, rgb=(0.0, 0.0, 0.0))
        texto_centralizado(0, 595, 56.0, RELATORIO_EMPRESA_ENDERECO, bold=False, size=8.3, rgb=(0.067, 0.094, 0.153))
        texto_centralizado(0, 595, 44.0, RELATORIO_EMPRESA_TELEFONE, bold=False, size=8.3, rgb=(0.067, 0.094, 0.153))
        texto_centralizado(0, 595, 32.0, RELATORIO_EMPRESA_EMAIL, bold=False, size=8.3, rgb=(0.067, 0.094, 0.153))

    def nova_pagina():
        nonlocal cmds
        desenhar_rodape()
        paginas_cmds.append("\n".join(cmds))
        cmds = []
        return desenhar_cabecalho_logo()

    # --- PÁGINA 1 ---
    y = desenhar_cabecalho_logo()

    texto_centralizado(0, 595, y, "RELATÓRIO DE MEDIDAS DE SEGURANÇA", bold=True, size=14.5, rgb=(0.0, 0.0, 0.0))
    y -= 22.0
    for l_sub in _quebrar_linha_pdf_largura(f"Avaliação de Segurança - {emp_txt}", LARGURA_UTIL, size=10.5):
        texto_centralizado(MARGEM_ESQ, LARGURA_UTIL, y, l_sub, bold=False, size=10.5, rgb=(0.067, 0.094, 0.153))
        y -= 14.0
    y -= 14.0

    # Tabela 2x2 de Metadados
    w_l1, w_v1, w_l2, w_v2 = 108.0, 134.0, 108.0, LARGURA_UTIL - 350.0
    cor_lbl_bg = (0.902, 0.902, 0.902)
    cor_borda = (0.749, 0.749, 0.749)

    def desenhar_linha_meta(lbl1, val1, lbl2, val2, y_topo):
        l_l1 = _quebrar_linha_pdf_largura(lbl1, w_l1 - 12, size=8.5, bold=True)
        l_v1 = _quebrar_linha_pdf_largura(val1, w_v1 - 12, size=9.0, bold=False)
        l_l2 = _quebrar_linha_pdf_largura(lbl2, w_l2 - 12, size=8.5, bold=True)
        l_v2 = _quebrar_linha_pdf_largura(val2, w_v2 - 12, size=9.0, bold=False)
        n_linhas = max(len(l_l1), len(l_v1), len(l_l2), len(l_v2))
        altura = max(28.0, n_linhas * 12.5 + 12.0)
        y_base = y_topo - altura

        x0 = MARGEM_ESQ
        retangulo(x0, y_base, w_l1, altura, fill_rgb=cor_lbl_bg, stroke_rgb=cor_borda, line_w=0.6)
        retangulo(x0 + w_l1, y_base, w_v1, altura, fill_rgb=(1, 1, 1), stroke_rgb=cor_borda, line_w=0.6)
        retangulo(x0 + w_l1 + w_v1, y_base, w_l2, altura, fill_rgb=cor_lbl_bg, stroke_rgb=cor_borda, line_w=0.6)
        retangulo(x0 + w_l1 + w_v1 + w_l2, y_base, w_v2, altura, fill_rgb=(1, 1, 1), stroke_rgb=cor_borda, line_w=0.6)

        for i, l in enumerate(l_l1):
            texto(x0 + 6, y_topo - 14 - i * 12, l, bold=True, size=8.5, rgb=(0.0, 0.0, 0.0))
        for i, l in enumerate(l_v1):
            texto(x0 + w_l1 + 6, y_topo - 14 - i * 12, l, bold=False, size=9.0)
        for i, l in enumerate(l_l2):
            texto(x0 + w_l1 + w_v1 + 6, y_topo - 14 - i * 12, l, bold=True, size=8.5, rgb=(0.0, 0.0, 0.0))
        for i, l in enumerate(l_v2):
            texto(x0 + w_l1 + w_v1 + w_l2 + 6, y_topo - 14 - i * 12, l, bold=False, size=9.0)
        return y_base

    y = desenhar_linha_meta("Empresa", emp_txt, "Data da avaliação", data_esp, y)
    y = desenhar_linha_meta("Responsável pela avaliação", resp_txt, "Documento", "Relatório de Medidas de Segurança", y)
    y -= 22.0

    # --- 1. OBJETIVO ---
    texto(MARGEM_ESQ, y, "1. OBJETIVO", bold=True, size=10.5, rgb=(0.0, 0.0, 0.0))
    y -= 18.0
    if medidas_validas:
        p1 = (
            f"Referente à avaliação de segurança realizada na {emp_txt} em {data_txt}, "
            "foram identificados alguns itens que necessitam de adequações e ações para que a "
            "empresa possa atender às legislações e normas de segurança vigentes."
        )
        p2 = "A equipe SegSerra recomenda que os seguintes itens sejam atendidos:"
        for parag in (p1, p2):
            for l in _quebrar_linha_pdf_largura(parag, LARGURA_UTIL, size=9.8):
                texto(MARGEM_ESQ, y, l, bold=False, size=9.8)
                y -= 14.0
            y -= 6.0
    else:
        p1 = (
            f"Referente à avaliação de segurança realizada na {emp_txt} em {data_txt}, "
            "não foram identificadas não conformidades ou pendências imediatas nos itens avaliados."
        )
        for l in _quebrar_linha_pdf_largura(p1, LARGURA_UTIL, size=9.8):
            texto(MARGEM_ESQ, y, l, bold=False, size=9.8)
            y -= 14.0
        y -= 6.0

    y -= 6.0

    # --- 2. PLANO DE MEDIDAS DE SEGURANÇA ---
    if y < Y_MIN_CONTEUDO + 80.0:
        y = nova_pagina()

    texto(MARGEM_ESQ, y, "2. PLANO DE MEDIDAS DE SEGURANÇA", bold=True, size=10.5, rgb=(0.0, 0.0, 0.0))
    y -= 16.0

    # Larguras das 5 colunas somando LARGURA_UTIL = 483 pt
    col_w = [36.0, 239.0, 74.0, 68.0, 66.0]
    col_titles = ["Item", "Medida", "Responsável", "Prazo", "Status"]
    cor_th_bg = (0.851, 0.886, 0.925)
    cor_th_borda = (0.580, 0.639, 0.722)

    def desenhar_cabecalho_tabela(y_topo):
        h_th = 24.0
        y_base = y_topo - h_th
        cx = MARGEM_ESQ
        for w, tit in zip(col_w, col_titles):
            retangulo(cx, y_base, w, h_th, fill_rgb=cor_th_bg, stroke_rgb=cor_th_borda, line_w=0.6)
            texto_centralizado(cx, w, y_topo - 15.5, tit, bold=True, size=8.8, rgb=(0.0, 0.0, 0.0))
            cx += w
        return y_base

    y = desenhar_cabecalho_tabela(y)

    if not medidas_validas:
        h_vazio = 28.0
        retangulo(MARGEM_ESQ, y - h_vazio, LARGURA_UTIL, h_vazio, fill_rgb=(1, 1, 1), stroke_rgb=cor_borda, line_w=0.6)
        texto_centralizado(
            MARGEM_ESQ,
            LARGURA_UTIL,
            y - 17.0,
            "Nenhuma não conformidade ou observação pendente registrada.",
            bold=False,
            size=8.8,
            rgb=(0.30, 0.35, 0.42),
        )
        y -= h_vazio
    else:
        for idx, m in enumerate(medidas_validas, start=1):
            l_item = [f"{idx:02d}"]
            l_med = _quebrar_linha_pdf_largura(str(m.get("medida") or "").strip(), col_w[1] - 12.0, size=8.6)
            l_resp = _quebrar_linha_pdf_largura(str(m.get("responsavel") or "Empresa").strip() or "Empresa", col_w[2] - 10.0, size=8.5)
            l_prazo = _quebrar_linha_pdf_largura(str(m.get("prazo") or "A definir").strip() or "A definir", col_w[3] - 10.0, size=8.5)
            l_stat = _quebrar_linha_pdf_largura(str(m.get("status") or "Pendente").strip() or "Pendente", col_w[4] - 10.0, size=8.5)

            max_linhas = max(len(l_med), len(l_resp), len(l_prazo), len(l_stat))
            altura_linha = max(24.0, max_linhas * 11.5 + 11.0)

            if y - altura_linha < Y_MIN_CONTEUDO:
                y = nova_pagina()
                y = desenhar_cabecalho_tabela(y)

            y_base = y - altura_linha
            cx = MARGEM_ESQ
            for w in col_w:
                retangulo(cx, y_base, w, altura_linha, fill_rgb=(1, 1, 1), stroke_rgb=cor_borda, line_w=0.6)
                cx += w

            # Centralização vertical do texto nas células
            def _desenhar_celula(x_col, w_col, linhas_c, centralizar=False, size_c=8.6):
                bloco_h = len(linhas_c) * 11.5
                y_ini_txt = y - ((altura_linha - bloco_h) / 2.0) - 8.5
                for i_l, lin in enumerate(linhas_c):
                    yy = y_ini_txt - i_l * 11.5
                    if centralizar:
                        texto_centralizado(x_col, w_col, yy, lin, bold=False, size=size_c)
                    else:
                        texto(x_col + 6.0, yy, lin, bold=False, size=size_c)

            x0 = MARGEM_ESQ
            _desenhar_celula(x0, col_w[0], l_item, centralizar=True, size_c=8.6)
            _desenhar_celula(x0 + col_w[0], col_w[1], l_med, centralizar=False, size_c=8.6)
            _desenhar_celula(x0 + col_w[0] + col_w[1], col_w[2], l_resp, centralizar=False, size_c=8.5)
            _desenhar_celula(x0 + col_w[0] + col_w[1] + col_w[2], col_w[3], l_prazo, centralizar=False, size_c=8.5)
            _desenhar_celula(x0 + col_w[0] + col_w[1] + col_w[2] + col_w[3], col_w[4], l_stat, centralizar=False, size_c=8.5)

            y = y_base

    # --- 3. CONSIDERAÇÕES FINAIS + ASSINATURA ---
    paragrafos_cons = [p.strip() for p in cons_txt.split("\n\n") if p.strip()]
    linhas_cons_blocos = [
        _quebrar_linha_pdf_largura(p, LARGURA_UTIL, size=9.8)
        for p in paragrafos_cons
    ]
    altura_cons_estimada = 24.0 + sum(len(bl) * 14.0 + 10.0 for bl in linhas_cons_blocos) + 115.0

    y -= 24.0
    if y - altura_cons_estimada < Y_MIN_CONTEUDO:
        y = nova_pagina()

    texto(MARGEM_ESQ, y, "3. CONSIDERAÇÕES FINAIS", bold=True, size=10.5, rgb=(0.0, 0.0, 0.0))
    y -= 18.0

    for bl in linhas_cons_blocos:
        for lin in bl:
            if y < Y_MIN_CONTEUDO + 18.0:
                y = nova_pagina()
            texto(MARGEM_ESQ, y, lin, bold=False, size=9.8)
            y -= 14.0
        y -= 8.0

    if y < Y_MIN_CONTEUDO + 95.0:
        y = nova_pagina()

    y -= 8.0
    linha(MARGEM_ESQ, y, MARGEM_ESQ + LARGURA_UTIL, y, stroke_rgb=(0.0, 0.0, 0.0), line_w=1.0)
    y -= 72.0

    # Linha de assinatura centralizada
    w_sig = 210.0
    x_sig = (595.0 - w_sig) / 2.0
    linha(x_sig, y, x_sig + w_sig, y, stroke_rgb=(0.20, 0.25, 0.33), line_w=0.8)
    texto_centralizado(
        MARGEM_ESQ,
        LARGURA_UTIL,
        y - 14.0,
        f"Responsável pela avaliação - {resp_txt}",
        bold=True,
        size=8.8,
        rgb=(0.0, 0.0, 0.0),
    )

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
        objetos.append(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream"
        )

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
