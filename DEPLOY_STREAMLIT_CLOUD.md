# Guia de Deploy — SegSerra CRM (Streamlit Community Cloud + PostgreSQL)

O CRM já está preparado para rodar localmente com SQLite (`crm_sistema.db`) e em produção no **Streamlit Community Cloud** com **PostgreSQL** (Supabase ou Neon), com segurança reforçada (PBKDF2-HMAC-SHA256, bloqueio contra força bruta, troca obrigatória da senha padrão e tokens criptográficos de 256 bits).

---

## 1. Criar o banco PostgreSQL gratuito na nuvem

Escolha **Supabase** (https://supabase.com) ou **Neon** (https://neon.tech):

1. Crie uma conta gratuita e um novo projeto (região recomendada: **South America / São Paulo**).
2. Copie a **Connection String** PostgreSQL no formato:
   ```text
   postgresql://USUARIO:SENHA@HOST:PORTA/BANCO?sslmode=require
   ```
   > No **Supabase**, abra **Connect → Connection String → Session Pooler** (IPv4 compatível com Streamlit Cloud).

---

## 2. (Opcional) Migrar seus dados atuais do SQLite para o PostgreSQL

Se quiser levar os clientes, serviços, propostas e atividades já cadastrados no seu `crm_sistema.db` local:

```powershell
$env:DATABASE_URL = "postgresql://USUARIO:SENHA@HOST:PORTA/BANCO?sslmode=require"
.venv\Scripts\python.exe migrar_sqlite_para_postgres.py
```

---

## 3. Enviar o código para um repositório privado no GitHub

Verifique se **nenhum arquivo `.db` ou `secrets.toml`** está sendo enviado (o `.gitignore` já bloqueia `*.db`, `backup_restauro/` e `.streamlit/secrets.toml`, mas mantém `.streamlit/config.toml`):

```powershell
git status
git add .
git commit -m "Prepara CRM SegSerra para deploy em nuvem com segurança e PostgreSQL"
git push origin main
```

> **Importante:** se `crm_sistema.db` já foi commitado em commits antigos do repositório, remova-o do rastreamento do Git com:
> `git rm --cached crm_sistema.db crm_sistema-old.db` antes de dar `git push`.

---

## 4. Publicar no Streamlit Community Cloud

1. Acesse [share.streamlit.io](https://share.streamlit.io) e conecte sua conta do GitHub.
2. Clique em **Create app → Deploy a public/private app from GitHub**.
3. Selecione:
   - **Repository:** seu repositório do CRM
   - **Branch:** `main`
   - **Main file path:** `app.py`
4. Clique em **Advanced settings → Secrets** e cole (usando seus valores reais, conforme `.streamlit/secrets.toml.example`):
   ```toml
   [database]
   url = "postgresql://USUARIO:SENHA@HOST:PORTA/BANCO?sslmode=require"

   [admin]
   initial_password = "SuaSenhaForteAqui2026"
   ```
5. Clique em **Deploy**!

Na primeira inicialização, `inicializar_db()` cria automaticamente todas as tabelas no PostgreSQL, popula o catálogo padrão e cria o usuário `admin` com a senha forte definida nos Secrets.
