# Endpoints e permissões Zendesk

Os escopos específicos abaixo são os indicados por rota ou pela documentação do recurso. A busca padrão e o export exigem `read`. A conta também aplica as permissões do usuário associado ao cliente OAuth. Para parâmetros e exemplos de chamadas MCP, consulte [Ferramentas](tools.md).

| Ferramenta | Endpoint GET | Escopo | Paginação |
| --- | --- | --- | --- |
| `search_tickets` | [`/api/v2/search`](https://developer.zendesk.com/api-reference/ticketing/ticket-management/search/#list-search-results) | `read` | Offset, até 100 por página e teto de 1.000 |
| `search_tickets` em `export` | [`/api/v2/search/export`](https://developer.zendesk.com/api-reference/ticketing/ticket-management/search/#export-search-results) | `read` | Cursor, sem contagem total |
| `get_ticket` | [`/api/v2/tickets/{id}`](https://developer.zendesk.com/api-reference/ticketing/tickets/tickets/#show-ticket) | `tickets:read` | — |
| `get_ticket_comments` | [`/api/v2/tickets/{id}/comments`](https://developer.zendesk.com/api-reference/ticketing/tickets/ticket_comments/#list-comments) | `tickets:read` | Cursor |
| `get_ticket_audits` | [`/api/v2/tickets/{id}/audits`](https://developer.zendesk.com/api-reference/ticketing/tickets/ticket_audits/#list-audits-for-a-ticket) | `tickets:read` | Cursor, com restrição para chamados arquivados |
| `get_side_conversations` | [`/api/v2/tickets/{id}/side_conversations`](https://developer.zendesk.com/api-reference/ticketing/side_conversation/side_conversation/#list-side-conversations) | `side_conversations:read` | Segue `next_page` quando fornecido |
| `get_side_conversation_events` | [`/api/v2/tickets/{id}/side_conversations/{side_id}/events`](https://developer.zendesk.com/api-reference/ticketing/side_conversation/side_conversation_event/#list-side-conversation-events) | [`side_conversations:read`](https://developer.zendesk.com/api-reference/ticketing/oauth/grant_type_tokens/#scope), que inclui eventos segundo a tabela de escopos | Segue `next_page` quando fornecido |
| `get_user` | [`/api/v2/users/{id}`](https://developer.zendesk.com/api-reference/ticketing/users/users/#show-user) | `users:read` | — |
| `get_organization` | [`/api/v2/organizations/{id}`](https://developer.zendesk.com/api-reference/ticketing/organizations/organizations/#show-organization) | `organizations:read` | — |
| `get_groups` | [`/api/v2/groups`](https://developer.zendesk.com/api-reference/ticketing/groups/groups/#list-groups) | `groups:read` | Cursor |
| `get_ticket_fields` | [`/api/v2/ticket_fields`](https://developer.zendesk.com/api-reference/ticketing/tickets/ticket_fields/#list-ticket-fields) | `account_settings:read` | Cursor |
| `get_ticket_custom_fields` | [`/api/v2/tickets/{id}`](https://developer.zendesk.com/api-reference/ticketing/tickets/tickets/#show-ticket) e, para títulos, [`/api/v2/ticket_fields/show_many`](https://developer.zendesk.com/api-reference/ticketing/tickets/ticket_fields/#show-many-ticket-fields) | `tickets:read` e `account_settings:read` para títulos | Seleção e paginação locais, com metadados em lote |
| `get_views` | [`/api/v2/views`](https://developer.zendesk.com/api-reference/ticketing/business-rules/views/#list-views) | `ticket_views:read` | Cursor |
| `health_check` | [`/api/v2/groups?page[size]=1`](https://developer.zendesk.com/api-reference/ticketing/groups/groups/#list-groups) | `groups:read` | Uma página, sem retornar registros |

## Componentes

- `config.py` aplica a precedência do ambiente, valida o rótulo do host, permite apenas `client_credentials` e restringe os escopos.
- `transport.py` configura HTTPX, timeouts, rejeita links de paginação externos ou de outra rota e trata erros com mensagens fixas.
- `detection/` usa o leitor de páginas de `ZendeskAPI` e consolida o lote antes da projeção MCP. [Arquitetura e persistência do Detection Engine](spec-detection-v0.3.0.md)
- `oauth.py` emite o token JSON via [POST /oauth/tokens](https://developer.zendesk.com/api-reference/ticketing/oauth/grant_type_tokens/). O TTL considera a resposta e o limite solicitado. Um lock compartilha o cache entre chamadas concorrentes. O processo renova ao se aproximar da expiração e repete a leitura uma vez após 401. Um segundo 401 invalida o token recusado.
- `api.py` aplica os contratos de leitura, valida o formato recebido e retém até 256 continuações por processo. As chaves são aleatórias, ligadas à rota e descartadas no reinício. A busca padrão usa `type:ticket`. O export usa `filter[type]=ticket`.
- `server.py` declara ferramentas FastMCP com entradas tipadas e anotações de leitura. `__main__.py` inicia e encerra o cliente HTTP junto com o servidor.

A listagem MCP recupera até uma página de dados por chamada. Em HTTP 429, respeita `Retry-After` em segundos ou em data HTTP. Se a espera exceder o limite local, devolve erro sem tentar antes do prazo. Em GET, o mesmo mecanismo cobre 500, 502, 503 e 504. Ausência de cabeçalho válido usa atraso exponencial. Timeout ou falha de rede retorna erro à ferramenta. [Rate limits Zendesk](https://developer.zendesk.com/api-reference/introduction/rate-limits/).

O servidor usa [stdio MCP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports), com stdout reservado para mensagens do protocolo. Erros das ferramentas são retornados pelo canal MCP. Os tipos e as anotações seguem a [especificação de ferramentas](https://modelcontextprotocol.io/specification/2025-11-25/server/tools). O cliente decide como apresentar e autorizar chamadas.

Os testes exercitam o handshake usado pelo FastMCP 3.4.13. A [revisão MCP 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports#backward-compatibility) descreve a compatibilidade com clientes e servidores de revisões anteriores. Clientes que exigem exclusivamente a nova versão do protocolo ficam fora da matriz testada.

A verificação documental cobre as rotas e seus escopos. O teste opcional com uma instância real verifica OAuth e grupos. A disponibilidade dos outros recursos depende da licença e do acesso do usuário OAuth.
