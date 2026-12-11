import os
import re
import hmac
import json
import sqlite3
import hashlib
import secrets
from urllib.parse import parse_qsl, unquote

try:
    import psycopg
except Exception:
    psycopg = None

ERROS_INTEGRIDADE = (sqlite3.IntegrityError,) + (
    (psycopg.errors.IntegrityError,) if psycopg is not None else ()
)

PBKDF2_ITERACOES = 600_000
_TABELAS_PERMITIDAS = {
    "usuarios",
    "permissoes_perfil",
    "servicos",
    "clientes",
    "atividades",
    "propostas",
    "checklists_visita",
    "configuracoes_sistema",
    "login_tentativas",
}
_TABELAS_COM_ID = {
    "usuarios",
    "servicos",
    "clientes",
    "atividades",
    "propostas",
    "checklists_visita",
}

ETAPAS_FUNIL = [
    "1. Prospecção / Lead",
    "2. Diagnóstico / Visita Técnica",
    "3. Proposta / Tabela Enviada",
    "4. Em Negociação",
    "5. Fechado (Cliente Ativo)",
    "Perdido / Inativo"
]

CATEGORIAS_CLIENTE = [
    "Prospecto",
    "Mensalista",
    "Credenciada"
]

STATUS_CLIENTE = [
    "Ativo",
    "Inativo"
]

PERFIS_PADRAO = [
    "Administrador",
    "Comercial / Atendimento",
    "Técnico SST"
]

PERMISSOES_PADRAO_POR_PERFIL = {
    "Administrador": {
        "telas": [
            "Dashboard",
            "Clientes (Consulta e Cadastro)",
            "Catálogo de Serviços",
            "Funil de Vendas (Pipeline)",
            "Lançar Atividades",
            "Agenda & Follow-ups",
            "Emissão de Propostas",
            "Checklist Visita Técnica",
            "Usuários e Senhas"
        ],
        "pode_editar": True,
        "pode_excluir": True
    },
    "Comercial / Atendimento": {
        "telas": [
            "Dashboard",
            "Clientes (Consulta e Cadastro)",
            "Catálogo de Serviços",
            "Funil de Vendas (Pipeline)",
            "Lançar Atividades",
            "Agenda & Follow-ups",
            "Emissão de Propostas"
        ],
        "pode_editar": True,
        "pode_excluir": False
    },
    "Técnico SST": {
        "telas": [
            "Dashboard",
            "Clientes (Consulta e Cadastro)",
            "Catálogo de Serviços",
            "Lançar Atividades",
            "Agenda & Follow-ups",
            "Checklist Visita Técnica"
        ],
        "pode_editar": True,
        "pode_excluir": False
    }
}

OPCOES_SERVICOS = [
    "Contrato Mensal (PGR + PCMSO + LTCAT + eSocial)",
    "Laudos Avulsos (PGR / PCMSO / LTCAT / AEP)",
    "Avaliação Psicossocial (COPSOQ II / NR-01)",
    "Exames Ocupacionais (Clínico + Complementares)",
    "Credenciamento (Clínica Parceira)",
    "Parceria Estratégica (Escritório Contábil)",
    "Treinamentos de NRs (NR-10, NR-12, NR-18, NR-35, CIPA)",
    "Outros"
]

CHAVE_CONFIG_MODELO_CHECKLIST = "modelo_checklist_sst"

MODELO_CHECKLIST_PADRAO = [
    {
        "id": "nr1",
        "titulo": "NR-1 – GRO / PGR",
        "ativo": True,
        "perguntas": [
            {"codigo": "1.1", "texto": "PGR atualizado e disponível?"},
            {"codigo": "1.2", "texto": "Inventário de riscos disponível?"},
            {"codigo": "1.3", "texto": "Plano de ação do PGR atualizado?"},
        ],
    },
    {
        "id": "nr5",
        "titulo": "NR-5 – CIPA",
        "ativo": True,
        "perguntas": [
            {"codigo": "2.1", "texto": "CIPA/representação aplicável constituída?"},
        ],
    },
    {
        "id": "nr6",
        "titulo": "NR-6 – EPI",
        "ativo": True,
        "perguntas": [
            {"codigo": "3.1", "texto": "EPIs adequados aos riscos da atividade?"},
            {"codigo": "3.2", "texto": "EPIs possuem CA quando aplicável?"},
            {"codigo": "3.3", "texto": "Existe controle de entrega de EPI?"},
        ],
    },
    {
        "id": "nr7",
        "titulo": "NR-7 – PCMSO",
        "ativo": True,
        "perguntas": [
            {"codigo": "4.1", "texto": "PCMSO vigente?"},
            {"codigo": "4.2", "texto": "Exames ocupacionais estão dentro da validade?"},
            {"codigo": "4.3", "texto": "ASOs estão disponíveis?"},
        ],
    },
    {
        "id": "nr9",
        "titulo": "NR-9 – AGENTES OCUPACIONAIS",
        "ativo": True,
        "perguntas": [
            {"codigo": "5.1", "texto": "Avaliações ocupacionais necessárias estão sendo realizadas?"},
            {"codigo": "5.2", "texto": "Medidas de controle estão implementadas?"},
            {"codigo": "5.3", "texto": "Produtos químicos estão identificados?"},
            {"codigo": "5.4", "texto": "FDS/FISPQ disponíveis quando aplicável?"},
        ],
    },
    {
        "id": "nr10",
        "titulo": "NR-10 – INSTALAÇÕES ELÉTRICAS",
        "ativo": True,
        "perguntas": [
            {"codigo": "6.1", "texto": "Quadros elétricos identificados e fechados?"},
            {"codigo": "6.2", "texto": "Instalações sem fios expostos/improvisações?"},
            {"codigo": "6.3", "texto": "Tomadas e extensões em condições seguras?"},
            {"codigo": "6.4", "texto": "Equipamentos possuem aterramento quando aplicável?"},
            {"codigo": "6.5", "texto": "Serviços elétricos realizados por pessoal autorizado?"},
            {"codigo": "6.6", "texto": "Há sinalização de risco elétrico?"},
        ],
    },
    {
        "id": "nr11",
        "titulo": "NR-11 – MOVIMENTAÇÃO / ARMAZENAGEM",
        "ativo": True,
        "perguntas": [
            {"codigo": "7.1", "texto": "Empilhadeiras em condições seguras?"},
            {"codigo": "7.2", "texto": "Operadores autorizados/capacitados?"},
            {"codigo": "7.3", "texto": "Inspeção da empilhadeira realizada?"},
            {"codigo": "7.4", "texto": "Capacidade de carga identificada?"},
            {"codigo": "7.5", "texto": "Cargas armazenadas de forma estável?"},
            {"codigo": "7.6", "texto": "Corredores de circulação livres?"},
            {"codigo": "7.7", "texto": "Pedestres estão protegidos da circulação de empilhadeiras?"},
        ],
    },
    {
        "id": "nr12",
        "titulo": "NR-12 – MÁQUINAS E EQUIPAMENTOS",
        "ativo": True,
        "perguntas": [
            {"codigo": "8.1", "texto": "Máquinas possuem proteções nas partes móveis?"},
            {"codigo": "8.2", "texto": "Proteções estão instaladas e funcionando?"},
            {"codigo": "8.3", "texto": "Paradas de emergência estão disponíveis quando aplicável?"},
            {"codigo": "8.4", "texto": "Sistemas de segurança estão funcionando?"},
            {"codigo": "8.5", "texto": "Zonas de perigo estão protegidas?"},
            {"codigo": "8.6", "texto": "Máquinas estão identificadas?"},
            {"codigo": "8.7", "texto": "Manutenções são realizadas com segurança?"},
            {"codigo": "8.8", "texto": "Há bloqueio de energias perigosas durante as intervenções?"},
            {"codigo": "8.9", "texto": "Operadores são capacitados?"},
            {"codigo": "8.10", "texto": "Não existem adaptações e/ou improvisações inseguras?"},
        ],
    },
    {
        "id": "nr13",
        "titulo": "NR-13 – VASOS DE PRESSÃO / COMPRESSORES",
        "ativo": True,
        "perguntas": [
            {"codigo": "9.1", "texto": "Documentação/registro disponível quando aplicável?"},
            {"codigo": "9.2", "texto": "Inspeção de segurança dentro do prazo?"},
        ],
    },
    {
        "id": "nr15_16",
        "titulo": "NR-15/16 – INSALUBRIDADE/PERICULOSIDADE",
        "ativo": True,
        "perguntas": [
            {"codigo": "10.1", "texto": "Possui LTIP Laudo Técnico de Insalubridade e Periculosidade?"},
        ],
    },
    {
        "id": "nr20",
        "titulo": "NR-20 – INFLAMÁVEIS / COMBUSTÍVEIS",
        "ativo": True,
        "perguntas": [
            {"codigo": "11.1", "texto": "Inflamáveis e combustíveis estão identificados?"},
            {"codigo": "11.2", "texto": "Tintas e solventes armazenados adequadamente?"},
            {"codigo": "11.3", "texto": "FDS/FISPQ disponíveis?"},
            {"codigo": "11.4", "texto": "Produtos estão armazenados em local adequado e ventilado?"},
            {"codigo": "11.5", "texto": "Áreas de armazenamento estão sinalizadas?"},
            {"codigo": "11.6", "texto": "Recipientes estão identificados e fechados?"},
            {"codigo": "11.7", "texto": "Trabalhadores possuem capacitação aplicável?"},
        ],
    },
    {
        "id": "cilindros",
        "titulo": "CILINDROS – OXIGÊNIO / GASES DE SOLDA",
        "ativo": True,
        "perguntas": [
            {"codigo": "11.8", "texto": "Cilindros estão identificados?"},
            {"codigo": "11.9", "texto": "Cilindros estão presos contra queda/tombamento?"},
            {"codigo": "11.10", "texto": "Cilindros estão afastados de fontes de calor?"},
        ],
    },
    {
        "id": "glp",
        "titulo": "GLP – EMPILHADEIRAS",
        "ativo": True,
        "perguntas": [
            {"codigo": "11.11", "texto": "Cilindros de GLP estão corretamente fixados?"},
            {"codigo": "11.12", "texto": "Troca de cilindros é realizada em local adequado?"},
        ],
    },
    {
        "id": "nr23",
        "titulo": "NR-23 – PROTEÇÃO CONTRA INCÊNDIO",
        "ativo": True,
        "perguntas": [
            {"codigo": "12.1", "texto": "Extintores estão disponíveis e adequados?"},
            {"codigo": "12.2", "texto": "Extintores estão sinalizados e acessíveis?"},
            {"codigo": "12.3", "texto": "Saídas de emergência estão desobstruídas?"},
            {"codigo": "12.4", "texto": "Rotas de fuga estão sinalizadas?"},
            {"codigo": "12.5", "texto": "Sistemas de combate a incêndio estão em condições adequadas?"},
            {"codigo": "12.6", "texto": "Possui PPCI?"},
            {"codigo": "12.7", "texto": "Treinamento RT15?"},
        ],
    },
    {
        "id": "nr24",
        "titulo": "NR-24 – CONDIÇÕES SANITÁRIAS E CONFORTO",
        "ativo": True,
        "perguntas": [
            {"codigo": "13.1", "texto": "Sanitários estão limpos e em condições adequadas?"},
            {"codigo": "13.2", "texto": "Há água potável disponível?"},
            {"codigo": "13.3", "texto": "Vestiários estão em condições adequadas quando aplicáveis?"},
            {"codigo": "13.4", "texto": "O local para refeições está adequado?"},
        ],
    },
    {
        "id": "nr33",
        "titulo": "NR-33 – ESPAÇOS CONFINADOS",
        "ativo": True,
        "perguntas": [
            {"codigo": "14.1", "texto": "Espaços confinados estão identificados?"},
            {"codigo": "14.2", "texto": "Espaços confinados estão sinalizados?"},
            {"codigo": "14.3", "texto": "Existe procedimento de entrada?"},
            {"codigo": "14.4", "texto": "Avaliação atmosférica é realizada quando aplicável?"},
            {"codigo": "14.5", "texto": "Trabalhadores são capacitados?"},
            {"codigo": "14.6", "texto": "PET é utilizada quando aplicável?"},
            {"codigo": "14.7", "texto": "Existe procedimento de emergência/resgate?"},
        ],
    },
    {
        "id": "nr35",
        "titulo": "NR-35 – TRABALHO EM ALTURA",
        "ativo": True,
        "perguntas": [
            {"codigo": "15.1", "texto": "Trabalhadores são capacitados?"},
            {"codigo": "15.2", "texto": "Há avaliação de risco antes da atividade?"},
            {"codigo": "15.3", "texto": "Equipamentos contra queda estão disponíveis?"},
            {"codigo": "15.4", "texto": "Equipamentos contra queda estão em condições adequadas?"},
            {"codigo": "15.5", "texto": "Escadas/plataformas estão em condições seguras?"},
            {"codigo": "15.6", "texto": "Existe procedimento de emergência/resgate?"},
        ],
    },
]

ITENS_CHECKLIST_SST = [
    (p["codigo"], p["texto"])
    for g in MODELO_CHECKLIST_PADRAO
    for p in g["perguntas"]
]


def gerar_hash_senha(senha):
    """Gera hash seguro PBKDF2-HMAC-SHA256 com salt aleatório único."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        str(senha).encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERACOES,
    ).hex()
    return f"pbkdf2_sha256${PBKDF2_ITERACOES}${salt}${dk}"


def hash_senha_eh_legado(hash_armazenado):
    return not str(hash_armazenado or "").startswith("pbkdf2_sha256$")


def verificar_senha(senha_digitada, hash_armazenado):
    """Valida senha contra PBKDF2-HMAC-SHA256 ou hash SHA-256 legado em tempo constante."""
    h = str(hash_armazenado or "")
    if not h:
        return False
    if h.startswith("pbkdf2_sha256$"):
        partes = h.split("$")
        if len(partes) != 4:
            return False
        _, iter_str, salt, dk_salvo = partes
        try:
            iters = int(iter_str)
        except ValueError:
            return False
        dk_calc = hashlib.pbkdf2_hmac(
            "sha256",
            str(senha_digitada).encode("utf-8"),
            salt.encode("utf-8"),
            iters,
        ).hex()
        return hmac.compare_digest(dk_calc, dk_salvo)
    # Compatibilidade transitória com hashes SHA-256 legados
    legacy_calc = hashlib.sha256(str(senha_digitada).encode("utf-8")).hexdigest()
    return hmac.compare_digest(legacy_calc, h)


def validar_forca_senha(senha):
    """Exige mínimo de 8 caracteres contendo ao menos uma letra e um número."""
    s = str(senha or "")
    if len(s) < 8:
        return False, "A senha deve ter pelo menos 8 caracteres."
    if not any(ch.isalpha() for ch in s) or not any(ch.isdigit() for ch in s):
        return False, "A senha deve conter letras e números."
    return True, ""


def obter_config_postgres():
    """Retorna (url_str, kwargs_dict) a partir de DATABASE_URL ou st.secrets['database']."""
    env_url = (os.environ.get("DATABASE_URL") or "").strip()
    if env_url:
        return env_url, None
    try:
        import streamlit as st

        if "database" in st.secrets:
            sec_db = st.secrets["database"]
            if "host" in sec_db and "user" in sec_db and "password" in sec_db:
                return "", {
                    "host": str(sec_db["host"]).strip(),
                    "port": int(sec_db.get("port", 5432)),
                    "dbname": str(sec_db.get("dbname", "postgres")).strip(),
                    "user": str(sec_db["user"]).strip(),
                    "password": str(sec_db["password"]),
                    "sslmode": str(sec_db.get("sslmode", "require")).strip(),
                }
            if "url" in sec_db:
                return str(sec_db["url"]).strip(), None
        if "DATABASE_URL" in st.secrets:
            return str(st.secrets["DATABASE_URL"]).strip(), None
    except Exception:
        pass
    return "", None


def obter_url_postgres():
    """Retorna a URL PostgreSQL (ou identificador de host se configurado em campos separados)."""
    url_str, kwargs_dict = obter_config_postgres()
    if url_str:
        return url_str
    if kwargs_dict:
        return f"postgresql://{kwargs_dict['host']}"
    return ""


def _parsear_uri_postgres(url_raw):
    """Converte URI postgresql:// em kwargs seguros para psycopg.connect (aceita caracteres especiais na senha)."""
    s = str(url_raw or "").strip()
    if s.lower().startswith("psql "):
        s = s[5:].strip()
    if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
        s = s[1:-1].strip()

    m_scheme = re.match(r"^(postgres(?:ql)?)://(.+)$", s, flags=re.IGNORECASE)
    if not m_scheme:
        return None

    resto = m_scheme.group(2)
    if "@" not in resto:
        return None

    cred_part, host_part = resto.rsplit("@", 1)
    if ":" in cred_part:
        user_raw, pwd_raw = cred_part.split(":", 1)
        user = unquote(user_raw.strip())
        password = unquote(pwd_raw)
    else:
        user = unquote(cred_part.strip())
        password = ""

    query_str = ""
    if "?" in host_part:
        host_path, query_str = host_part.split("?", 1)
    else:
        host_path = host_part

    if "/" in host_path:
        host_port, dbname_raw = host_path.split("/", 1)
        dbname = unquote(dbname_raw.strip()) or "postgres"
    else:
        host_port = host_path
        dbname = "postgres"

    if ":" in host_port:
        host, port_str = host_port.rsplit(":", 1)
        try:
            port = int(port_str.strip())
        except ValueError:
            port = 5432
    else:
        host = host_port
        port = 5432

    params = {
        "host": host.strip(),
        "port": port,
        "dbname": dbname,
        "user": user,
        "password": password,
        "sslmode": "require",
    }
    if query_str:
        for k, v in parse_qsl(query_str, keep_blank_values=False):
            if k in ("sslmode", "connect_timeout", "application_name", "options"):
                params[k] = v
    return params


def _obter_senha_admin_inicial():
    env_pwd = (os.environ.get("CRM_ADMIN_INITIAL_PASSWORD") or "").strip()
    if env_pwd:
        return env_pwd, False
    try:
        import streamlit as st

        if "admin" in st.secrets and "initial_password" in st.secrets["admin"]:
            pwd = str(st.secrets["admin"]["initial_password"]).strip()
            if pwd:
                return pwd, False
    except Exception:
        pass
    # Fallback local de desenvolvimento: exige troca obrigatória no primeiro login
    return "1234", True


def usando_postgres():
    return bool(obter_url_postgres())


def _substituir_placeholders_pg(sql):
    """Converte placeholders '?' do SQLite para '%s' do psycopg sem alterar literais entre aspas simples."""
    saida = []
    em_aspas = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            saida.append(ch)
            if em_aspas and i + 1 < n and sql[i + 1] == "'":
                saida.append("'")
                i += 2
                continue
            em_aspas = not em_aspas
        elif ch == "?" and not em_aspas:
            saida.append("%s")
        elif ch == "%" and not em_aspas:
            saida.append("%%")
        else:
            saida.append(ch)
        i += 1
    return "".join(saida)


def _adaptar_sql_para_postgres(sql):
    s = sql.strip()
    s = re.sub(
        r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
        "SERIAL PRIMARY KEY",
        s,
        flags=re.IGNORECASE,
    )
    tinha_or_ignore = bool(re.search(r"INSERT\s+OR\s+IGNORE\s+INTO", s, flags=re.IGNORECASE))
    if tinha_or_ignore:
        s = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", s, flags=re.IGNORECASE)
        if "ON CONFLICT" not in s.upper():
            s = s.rstrip(";") + " ON CONFLICT DO NOTHING"
    s = _substituir_placeholders_pg(s)
    return s


class _PostgresCursorWrapper:
    def __init__(self, inner_cursor):
        self._inner = inner_cursor
        self.lastrowid = None

    @property
    def description(self):
        return self._inner.description

    @property
    def rowcount(self):
        return self._inner.rowcount

    def execute(self, sql, params=None):
        sql_strip = str(sql or "").strip()
        if sql_strip.upper().startswith("PRAGMA "):
            return self
        sql_pg = _adaptar_sql_para_postgres(sql_strip)
        m_ins = re.match(r"INSERT\s+INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)", sql_pg, flags=re.IGNORECASE)
        adicionar_returning = (
            m_ins is not None
            and m_ins.group(1).lower() in _TABELAS_COM_ID
            and "RETURNING" not in sql_pg.upper()
            and "ON CONFLICT" not in sql_pg.upper()
        )
        if adicionar_returning:
            sql_pg = sql_pg.rstrip(";") + " RETURNING id"

        if params is None:
            self._inner.execute(sql_pg)
        else:
            self._inner.execute(sql_pg, tuple(params) if not isinstance(params, dict) else params)

        if adicionar_returning:
            row = self._inner.fetchone()
            self.lastrowid = int(row[0]) if row and row[0] is not None else None
        return self

    def executemany(self, sql, seq_of_params):
        sql_pg = _adaptar_sql_para_postgres(str(sql or ""))
        self._inner.executemany(sql_pg, seq_of_params)
        return self

    def fetchone(self):
        return self._inner.fetchone()

    def fetchall(self):
        return self._inner.fetchall()

    def fetchmany(self, size=None):
        if size is None:
            return self._inner.fetchmany()
        return self._inner.fetchmany(size)

    def close(self):
        self._inner.close()

    def __iter__(self):
        return iter(self._inner)


class _PostgresConnectionWrapper:
    eh_postgres = True

    def __init__(self, inner_conn):
        self._inner = inner_conn

    def cursor(self):
        return _PostgresCursorWrapper(self._inner.cursor())

    def execute(self, sql, params=None):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        self._inner.commit()

    def rollback(self):
        self._inner.rollback()

    def close(self):
        self._inner.close()


def conectar_db():
    url_pg, kwargs_pg = obter_config_postgres()
    if url_pg or kwargs_pg:
        if psycopg is None:
            raise RuntimeError("Driver 'psycopg' não instalado para conexão PostgreSQL.")
        if kwargs_pg is not None:
            conn_pg = psycopg.connect(**kwargs_pg, autocommit=False)
        else:
            parsed = _parsear_uri_postgres(url_pg)
            if parsed is not None:
                conn_pg = psycopg.connect(**parsed, autocommit=False)
            else:
                conn_pg = psycopg.connect(url_pg, autocommit=False)
        return _PostgresConnectionWrapper(conn_pg)
    conn = sqlite3.connect("crm_sistema.db")
    conn.execute("PRAGMA foreign_keys = 1")
    return conn


def obter_colunas_tabela(conn, tabela):
    nome_tbl = str(tabela or "").strip().lower()
    if nome_tbl not in _TABELAS_PERMITIDAS:
        raise ValueError(f"Tabela não autorizada: {tabela}")
    if getattr(conn, "eh_postgres", False):
        rows = conn.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = ?
            """,
            (nome_tbl,),
        ).fetchall()
        return [r[0] for r in rows]
    return [col[1] for col in conn.execute(f"PRAGMA table_info({nome_tbl})").fetchall()]


def _popular_permissoes_padrao(cursor):
    for perfil, cfg in PERMISSOES_PADRAO_POR_PERFIL.items():
        telas_json = json.dumps(cfg["telas"], ensure_ascii=False)
        cursor.execute("""
            INSERT OR IGNORE INTO permissoes_perfil (perfil, telas_json, pode_editar, pode_excluir)
            VALUES (?, ?, ?, ?)
        """, (
            perfil,
            telas_json,
            1 if cfg["pode_editar"] else 0,
            1 if cfg["pode_excluir"] else 0
        ))


def _popular_servicos_padrao(cursor):
    """Popula os serviços padrão apenas uma única vez em bancos recém-criados (nunca recria excluídos)."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS configuracoes_sistema (
            chave TEXT PRIMARY KEY,
            valor TEXT NOT NULL
        )
    """)
    ja_init = cursor.execute(
        "SELECT valor FROM configuracoes_sistema WHERE chave = ?",
        ("servicos_padrao_inicializados",),
    ).fetchone()
    if ja_init is not None:
        return

    qtd_serv = cursor.execute("SELECT COUNT(*) FROM servicos").fetchone()[0]
    if int(qtd_serv or 0) == 0:
        for nome_serv in OPCOES_SERVICOS:
            cursor.execute("""
                INSERT OR IGNORE INTO servicos (nome, descricao, valor_padrao, ativo)
                VALUES (?, ?, 0.0, 1)
            """, (nome_serv, "Serviço padrão SegSerra SST"))

    cursor.execute("""
        INSERT OR IGNORE INTO configuracoes_sistema (chave, valor)
        VALUES (?, ?)
    """, ("servicos_padrao_inicializados", "1"))


def obter_servicos_cadastrados(apenas_ativos=False):
    conn = conectar_db()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS servicos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT UNIQUE NOT NULL,
            descricao TEXT DEFAULT '',
            valor_padrao REAL DEFAULT 0.0,
            ativo INTEGER DEFAULT 1
        )
    """)
    conn.commit()

    if apenas_ativos:
        rows = cursor.execute(
            "SELECT id, nome, descricao, valor_padrao, ativo FROM servicos WHERE ativo = 1 ORDER BY id ASC"
        ).fetchall()
    else:
        rows = cursor.execute(
            "SELECT id, nome, descricao, valor_padrao, ativo FROM servicos ORDER BY id ASC"
        ).fetchall()
    conn.close()
    return [
        {
            "id": r[0],
            "nome": r[1],
            "descricao": r[2] or "",
            "valor_padrao": float(r[3] or 0.0),
            "ativo": bool(r[4]),
        }
        for r in rows
    ]


def obter_opcoes_servicos_nomes(apenas_ativos=True):
    servicos = obter_servicos_cadastrados(apenas_ativos=apenas_ativos)
    nomes = [s["nome"] for s in servicos if s.get("nome")]
    return nomes if nomes else list(OPCOES_SERVICOS)


def obter_permissoes_perfil(perfil):
    perfil_nome = (perfil or "Comercial / Atendimento").strip()
    if perfil_nome == "Administrador":
        padrao = PERMISSOES_PADRAO_POR_PERFIL["Administrador"]
        return {
            "telas": list(padrao["telas"]),
            "pode_editar": True,
            "pode_excluir": True
        }

    conn = conectar_db()
    row = conn.execute("""
        SELECT telas_json, pode_editar, pode_excluir
        FROM permissoes_perfil
        WHERE perfil = ?
    """, (perfil_nome,)).fetchone()
    conn.close()

    if row:
        try:
            telas = json.loads(row[0] or "[]")
        except Exception:
            telas = []
        return {
            "telas": telas,
            "pode_editar": bool(row[1]),
            "pode_excluir": bool(row[2])
        }

    padrao = PERMISSOES_PADRAO_POR_PERFIL.get(
        perfil_nome,
        PERMISSOES_PADRAO_POR_PERFIL["Comercial / Atendimento"]
    )
    return {
        "telas": list(padrao["telas"]),
        "pode_editar": bool(padrao["pode_editar"]),
        "pode_excluir": bool(padrao["pode_excluir"])
    }


def inicializar_db():
    conn = conectar_db()
    cursor = conn.cursor()

    # 1. Tabela de Usuários (Múltiplos Acessos e Perfis)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario TEXT UNIQUE NOT NULL,
            nome_completo TEXT NOT NULL,
            senha_hash TEXT NOT NULL,
            perfil TEXT DEFAULT 'Comercial / Atendimento',
            ativo INTEGER DEFAULT 1,
            precisa_trocar_senha INTEGER DEFAULT 0
        )
    """)

    colunas_usuarios = obter_colunas_tabela(conn, "usuarios")
    if "precisa_trocar_senha" not in colunas_usuarios:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN precisa_trocar_senha INTEGER DEFAULT 0")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS login_tentativas (
            usuario TEXT PRIMARY KEY,
            tentativas INTEGER DEFAULT 0,
            bloqueado_ate TEXT DEFAULT ''
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS permissoes_perfil (
            perfil TEXT PRIMARY KEY,
            telas_json TEXT NOT NULL,
            pode_editar INTEGER DEFAULT 1,
            pode_excluir INTEGER DEFAULT 0
        )
    """)
    _popular_permissoes_padrao(cursor)

    # Tabela de Serviços (Catálogo cadastrável/editável)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS servicos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT UNIQUE NOT NULL,
            descricao TEXT DEFAULT '',
            valor_padrao REAL DEFAULT 0.0,
            ativo INTEGER DEFAULT 1
        )
    """)
    _popular_servicos_padrao(cursor)

    # Garante que exista pelo menos o usuário admin inicial
    qtd_usuarios = cursor.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0]
    if qtd_usuarios == 0:
        senha_ini, forcar_troca = _obter_senha_admin_inicial()
        cursor.execute("""
            INSERT INTO usuarios (usuario, nome_completo, senha_hash, perfil, ativo, precisa_trocar_senha)
            VALUES (?, ?, ?, ?, 1, ?)
        """, ("admin", "Administrador Geral", gerar_hash_senha(senha_ini), "Administrador", 1 if forcar_troca else 0))

    # 2. Tabela de Clientes
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS clientes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cnpj TEXT UNIQUE NOT NULL,
            razao_social TEXT NOT NULL,
            nome_fantasia TEXT,
            responsavel_pf TEXT NOT NULL,
            cpf_responsavel TEXT DEFAULT '',
            telefone TEXT,
            email TEXT,
            cep TEXT,
            logradouro TEXT,
            numero TEXT,
            complemento TEXT,
            bairro TEXT,
            cidade TEXT,
            uf TEXT,
            categoria TEXT DEFAULT 'Prospecto',
            status_cliente TEXT DEFAULT 'Ativo',
            cnae_principal TEXT DEFAULT '',
            cnaes_secundarios TEXT DEFAULT '',
            etapa_funil TEXT DEFAULT '1. Prospecção / Lead',
            valor_estimado REAL DEFAULT 0.0,
            servico_interesse TEXT DEFAULT '',
            proximo_contato TEXT DEFAULT '',
            observacoes TEXT DEFAULT ''
        )
    """)

    colunas_clientes = obter_colunas_tabela(conn, "clientes")
    for col in ["cep", "logradouro", "numero", "complemento", "bairro", "cidade", "uf"]:
        if col not in colunas_clientes:
            cursor.execute(f"ALTER TABLE clientes ADD COLUMN {col} TEXT DEFAULT ''")

    if "categoria" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN categoria TEXT DEFAULT 'Prospecto'")
    if "status_cliente" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN status_cliente TEXT DEFAULT 'Ativo'")
    if "cnae_principal" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN cnae_principal TEXT DEFAULT ''")
    if "cnaes_secundarios" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN cnaes_secundarios TEXT DEFAULT ''")
    if "etapa_funil" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN etapa_funil TEXT DEFAULT '1. Prospecção / Lead'")
    if "valor_estimado" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN valor_estimado REAL DEFAULT 0.0")
    if "servico_interesse" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN servico_interesse TEXT DEFAULT ''")
    if "proximo_contato" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN proximo_contato TEXT DEFAULT ''")
    if "observacoes" not in colunas_clientes:
        cursor.execute("ALTER TABLE clientes ADD COLUMN observacoes TEXT DEFAULT ''")

    # 3. Tabela de Atividades (Movimentações)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS atividades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cliente_id INTEGER NOT NULL,
            data TEXT NOT NULL,
            horario TEXT NOT NULL,
            hora_inicio TEXT DEFAULT '',
            hora_fim TEXT DEFAULT '',
            tempo_total TEXT DEFAULT '',
            modalidade TEXT NOT NULL,
            descricao TEXT NOT NULL,
            atendente TEXT DEFAULT 'Administrador',
            FOREIGN KEY (cliente_id) REFERENCES clientes (id)
        )
    """)

    colunas_ativ = obter_colunas_tabela(conn, "atividades")
    for col in ["hora_inicio", "hora_fim", "tempo_total", "atendente"]:
        if col not in colunas_ativ:
            cursor.execute(f"ALTER TABLE atividades ADD COLUMN {col} TEXT DEFAULT 'Administrador'")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS propostas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cliente_id INTEGER NOT NULL,
            data_emissao TEXT NOT NULL,
            solicitante TEXT NOT NULL,
            contatos TEXT DEFAULT '',
            servicos TEXT NOT NULL,
            itens_json TEXT DEFAULT '[]',
            valor_investimento REAL DEFAULT 0.0,
            condicoes_pagamento TEXT DEFAULT '',
            observacoes_art TEXT DEFAULT '',
            responsavel_emissao TEXT DEFAULT 'Administrador',
            status_proposta TEXT DEFAULT 'Aguardando Aceite',
            token_aceite TEXT DEFAULT '',
            data_aceite TEXT DEFAULT '',
            texto_proposta TEXT NOT NULL,
            FOREIGN KEY (cliente_id) REFERENCES clientes (id)
        )
    """)

    colunas_prop = obter_colunas_tabela(conn, "propostas")
    if "itens_json" not in colunas_prop:
        cursor.execute("ALTER TABLE propostas ADD COLUMN itens_json TEXT DEFAULT '[]'")
    if "status_proposta" not in colunas_prop:
        cursor.execute("ALTER TABLE propostas ADD COLUMN status_proposta TEXT DEFAULT 'Aguardando Aceite'")
    if "token_aceite" not in colunas_prop:
        cursor.execute("ALTER TABLE propostas ADD COLUMN token_aceite TEXT DEFAULT ''")
    if "data_aceite" not in colunas_prop:
        cursor.execute("ALTER TABLE propostas ADD COLUMN data_aceite TEXT DEFAULT ''")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS checklists_visita (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cliente_id INTEGER NOT NULL,
            data_visita TEXT NOT NULL,
            hora_inicio TEXT DEFAULT '',
            hora_fim TEXT DEFAULT '',
            responsavel_tecnico TEXT NOT NULL,
            pessoas_acompanhamento TEXT DEFAULT '',
            respostas_json TEXT NOT NULL,
            obs_grupos_json TEXT DEFAULT '{}',
            qtd_sim INTEGER DEFAULT 0,
            qtd_nao INTEGER DEFAULT 0,
            qtd_na INTEGER DEFAULT 0,
            observacoes_gerais TEXT DEFAULT '',
            FOREIGN KEY (cliente_id) REFERENCES clientes (id)
        )
    """)

    colunas_chk = obter_colunas_tabela(conn, "checklists_visita")
    if "hora_inicio" not in colunas_chk:
        cursor.execute("ALTER TABLE checklists_visita ADD COLUMN hora_inicio TEXT DEFAULT ''")
    if "hora_fim" not in colunas_chk:
        cursor.execute("ALTER TABLE checklists_visita ADD COLUMN hora_fim TEXT DEFAULT ''")
    if "pessoas_acompanhamento" not in colunas_chk:
        cursor.execute("ALTER TABLE checklists_visita ADD COLUMN pessoas_acompanhamento TEXT DEFAULT ''")
    if "obs_grupos_json" not in colunas_chk:
        cursor.execute("ALTER TABLE checklists_visita ADD COLUMN obs_grupos_json TEXT DEFAULT '{}'")
    if "modelo_snapshot_json" not in colunas_chk:
        cursor.execute("ALTER TABLE checklists_visita ADD COLUMN modelo_snapshot_json TEXT DEFAULT ''")
    if "nao_conformidades_json" not in colunas_chk:
        cursor.execute("ALTER TABLE checklists_visita ADD COLUMN nao_conformidades_json TEXT DEFAULT '[]'")
    if "relatorio_medidas_json" not in colunas_chk:
        cursor.execute("ALTER TABLE checklists_visita ADD COLUMN relatorio_medidas_json TEXT DEFAULT ''")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS configuracoes_sistema (
            chave TEXT PRIMARY KEY,
            valor TEXT NOT NULL
        )
    """)

    conn.commit()
    conn.close()


def obter_modelo_checklist_padrao():
    """Retorna cópia profunda do modelo padrão de grupos e perguntas de SST."""
    return json.loads(json.dumps(MODELO_CHECKLIST_PADRAO, ensure_ascii=False))


def obter_modelo_checklist():
    """Carrega o modelo de questionário personalizado do banco ou retorna o modelo padrão."""
    raw = obter_configuracao(CHAVE_CONFIG_MODELO_CHECKLIST, "")
    if raw:
        try:
            dados = json.loads(raw)
            if isinstance(dados, list) and len(dados) > 0:
                return dados
        except Exception:
            pass
    return obter_modelo_checklist_padrao()


def salvar_modelo_checklist(grupos):
    """Salva o modelo de grupos e perguntas de checklist no banco."""
    salvar_configuracao(
        CHAVE_CONFIG_MODELO_CHECKLIST,
        json.dumps(grupos, ensure_ascii=False),
    )


def obter_configuracao(chave, padrao=""):
    conn = conectar_db()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS configuracoes_sistema (
            chave TEXT PRIMARY KEY,
            valor TEXT NOT NULL
        )
        """
    )
    row = conn.execute(
        "SELECT valor FROM configuracoes_sistema WHERE chave = ?",
        (str(chave),),
    ).fetchone()
    conn.close()
    if row and row[0] is not None:
        return str(row[0])
    return padrao


def salvar_configuracao(chave, valor):
    conn = conectar_db()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS configuracoes_sistema (
            chave TEXT PRIMARY KEY,
            valor TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        INSERT INTO configuracoes_sistema (chave, valor)
        VALUES (?, ?)
        ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor
        """,
        (str(chave), str(valor)),
    )
    conn.commit()
    conn.close()


def obter_modelo_checklist_padrao():
    """Retorna cópia profunda do modelo padrão de grupos e perguntas de SST."""
    return json.loads(json.dumps(MODELO_CHECKLIST_PADRAO, ensure_ascii=False))


def obter_modelo_checklist():
    """Carrega o modelo de questionário personalizado do banco ou retorna o modelo padrão."""
    raw = obter_configuracao(CHAVE_CONFIG_MODELO_CHECKLIST, "")
    if raw:
        try:
            dados = json.loads(raw)
            if isinstance(dados, list) and len(dados) > 0:
                return dados
        except Exception:
            pass
    return obter_modelo_checklist_padrao()


def salvar_modelo_checklist(grupos):
    """Salva o modelo de grupos e perguntas de checklist no banco."""
    salvar_configuracao(
        CHAVE_CONFIG_MODELO_CHECKLIST,
        json.dumps(grupos, ensure_ascii=False),
    )
