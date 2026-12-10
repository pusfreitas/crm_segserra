"""
Script opcional para migrar os dados locais de crm_sistema.db (SQLite)
para o banco PostgreSQL em nuvem (Supabase / Neon).

Uso no PowerShell:
    $env:DATABASE_URL = "postgresql://usuario:senha@host:5432/banco?sslmode=require"
    .venv\\Scripts\\python.exe migrar_sqlite_para_postgres.py
"""
import os
import sys
import sqlite3
import database

TABELAS_ORDEM = [
    ("usuarios", ["id", "usuario", "nome_completo", "senha_hash", "perfil", "ativo", "precisa_trocar_senha"]),
    ("permissoes_perfil", ["perfil", "telas_json", "pode_editar", "pode_excluir"]),
    ("servicos", ["id", "nome", "descricao", "valor_padrao", "ativo"]),
    (
        "clientes",
        [
            "id", "cnpj", "razao_social", "nome_fantasia", "responsavel_pf",
            "cpf_responsavel", "telefone", "email", "cep", "logradouro",
            "numero", "complemento", "bairro", "cidade", "uf", "categoria",
            "status_cliente", "cnae_principal", "cnaes_secundarios",
            "etapa_funil", "valor_estimado", "servico_interesse",
            "proximo_contato", "observacoes",
        ],
    ),
    (
        "atividades",
        [
            "id", "cliente_id", "data", "horario", "hora_inicio", "hora_fim",
            "tempo_total", "modalidade", "descricao", "atendente",
        ],
    ),
    (
        "propostas",
        [
            "id", "cliente_id", "data_emissao", "solicitante", "contatos",
            "servicos", "itens_json", "valor_investimento", "condicoes_pagamento",
            "observacoes_art", "responsavel_emissao", "status_proposta",
            "token_aceite", "data_aceite", "texto_proposta",
        ],
    ),
    (
        "checklists_visita",
        [
            "id", "cliente_id", "data_visita", "hora_inicio", "hora_fim",
            "responsavel_tecnico", "pessoas_acompanhamento", "respostas_json",
            "obs_grupos_json", "qtd_sim", "qtd_nao", "qtd_na", "observacoes_gerais",
        ],
    ),
    ("configuracoes_sistema", ["chave", "valor"]),
]

TABELAS_COM_SEQ = ["usuarios", "servicos", "clientes", "atividades", "propostas", "checklists_visita"]


def migrar(sqlite_path="crm_sistema.db"):
    url_pg = database.obter_url_postgres()
    if not url_pg:
        print("ERRO: Defina a variável de ambiente DATABASE_URL (ou .streamlit/secrets.toml) com a URL PostgreSQL.")
        sys.exit(1)
    if not os.path.exists(sqlite_path):
        print(f"ERRO: Arquivo SQLite não encontrado: {sqlite_path}")
        sys.exit(1)

    print("1. Inicializando schema no PostgreSQL...")
    database.inicializar_db()

    conn_sq = sqlite3.connect(sqlite_path)
    conn_pg = database.conectar_db()

    try:
        # Limpa dados padrão inseridos no banco novo apenas se o SQLite tiver registros reais
        for tabela, cols_esperadas in TABELAS_ORDEM:
            cols_sq = [c[1] for c in conn_sq.execute(f"PRAGMA table_info({tabela})").fetchall()]
            if not cols_sq:
                print(f"   - Tabela '{tabela}' não existe no SQLite; pulando.")
                continue
            cols_comuns = [c for c in cols_esperadas if c in cols_sq]
            rows = conn_sq.execute(f"SELECT {', '.join(cols_comuns)} FROM {tabela}").fetchall()
            if not rows:
                print(f"   - Tabela '{tabela}': 0 registros.")
                continue

            placeholders = ", ".join(["?"] * len(cols_comuns))
            sql_ins = f"INSERT INTO {tabela} ({', '.join(cols_comuns)}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"
            cur_pg = conn_pg.cursor()
            for r in rows:
                cur_pg.execute(sql_ins, r)
            conn_pg.commit()
            print(f"   - Tabela '{tabela}': {len(rows)} registro(s) processado(s).")

        # Sincroniza as sequences SERIAL do PostgreSQL com o maior ID migrado
        cur_pg = conn_pg.cursor()
        for tbl in TABELAS_COM_SEQ:
            cur_pg.execute(
                f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), COALESCE((SELECT MAX(id) FROM {tbl}), 1), true)"
            )
        conn_pg.commit()
        print("2. Migração concluída e sequences PostgreSQL sincronizadas com sucesso!")
    finally:
        conn_sq.close()
        conn_pg.close()


if __name__ == "__main__":
    migrar()
