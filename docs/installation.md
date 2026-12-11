# Instalação local

## 1. Prepare a venv

Instale Python 3.11+ para seu usuário. Abra a pasta deste repositório em um terminal. No Windows PowerShell:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m pip show zendesk-mcp
```

Se o launcher `py` estiver ausente, use `python -m venv .venv`. A chamada direta ao executável dispensa ativar a venv ou mudar a política do PowerShell.

Em macOS ou Linux, com Python 3.11+ disponível como `python3`:

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install .
./.venv/bin/python -m pip show zendesk-mcp
```

Use o caminho absoluto do executável da venv ao configurar o cliente. Para obter o caminho no PowerShell, execute `(Resolve-Path .\.venv\Scripts\python.exe).Path`. Em macOS/Linux, use `printf '%s\n' "$PWD/.venv/bin/python"`.

## 2. Configure OAuth no Zendesk

No Admin Center, abra **Apps and integrations → APIs → OAuth clients**. Se ainda não houver um cliente para o MCP, peça ao administrador para usar **Add OAuth client**, escolher um cliente **confidencial** habilitado para `client_credentials` e associá-lo a um usuário com acesso aos recursos consultados. Guarde o **Unique identifier** como `ZENDESK_CLIENT_ID` e copie o segredo ao salvar como `ZENDESK_CLIENT_SECRET`. O escopo `read` precisa estar autorizado no cliente para busca e exportação. Para integração sem busca, consulte os escopos específicos na [referência de endpoints](api-reference.md). [Configuração do cliente OAuth no Zendesk](https://support.zendesk.com/hc/en-us/articles/4408845965210-Using-OAuth-authentication-with-your-application)

No Kiro Crew, prefira o [Secrets Vault](kiro.md). Para Codex e Claude, copie `.env.example` para `.env` local com `Copy-Item .env.example .env` no PowerShell ou `cp .env.example .env` em macOS/Linux. Edite a cópia com seu subdomínio, ID e segredo. Os modelos dos clientes usam o caminho absoluto desse arquivo. Proteja o arquivo com as permissões do seu usuário. Evite colocar credenciais nos arquivos de configuração do cliente.

| Variável | Valor esperado |
| --- | --- |
| `ZENDESK_SUBDOMAIN` | Somente o rótulo anterior a `.zendesk.com`, sem protocolo |
| `ZENDESK_CLIENT_ID` e `ZENDESK_CLIENT_SECRET` | Identificador e segredo do cliente confidencial |
| `ZENDESK_SCOPE` | Use `read` para o conjunto de ferramentas com busca. A configuração sem variável usa `read side_conversations:read` |
| `ZENDESK_GRANT_TYPE` | `client_credentials` por padrão |
| `ZENDESK_TOKEN_EXPIRES_IN` | 3600 s por padrão, entre 300 e 172800 |
| `ZENDESK_TIMEOUT_SECONDS` e `ZENDESK_CONNECT_TIMEOUT_SECONDS` | 15 s e 5 s por padrão |
| `ZENDESK_MAX_RETRIES` e `ZENDESK_MAX_RETRY_WAIT_SECONDS` | 2 tentativas adicionais e espera máxima de 15 s por tentativa |
| `ZENDESK_CACHE_TTL_SECONDS` e `ZENDESK_CACHE_MAX_ENTRIES` | 60 s e 64 entradas. Use zero para desativar |

Variáveis já presentes no processo têm prioridade sobre o arquivo. Use `--env-file <caminho-absoluto>` para indicar o arquivo correto. Use `--no-env-file` quando o cliente injeta todas as chaves pelo ambiente. Sem opção, o MCP procura `.env` no diretório de trabalho.

## 3. Conecte e verifique

Siga o guia do [Kiro Crew](kiro.md), [Codex](codex.md) ou [Claude](claude.md). A conexão exige acesso HTTPS direto ao subdomínio configurado. Para atualizar, reinstale o pacote na mesma venv e reinicie o processo MCP do cliente. Confira a versão retornada por `health_check`.

Para teste automatizado em conta real, instale com `pip install -e ".[test]"` e, somente com autorização, defina `ZENDESK_RUN_INTEGRATION=1` no processo que executa `python -m pytest -m integration` na pasta do projeto. O teste emite um token e lê uma página mínima de grupos. Retire a variável depois do teste.
