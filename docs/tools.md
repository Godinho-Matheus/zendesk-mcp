# Ferramentas e respostas MCP

## scan_ticket_patterns

Inicie com `start_at` e `end_at` em ISO 8601, com fuso e precisão de segundos. `rule_profile` assume `argos-v1`. Para comparar volume, informe também `baseline_start_at` e `baseline_end_at`, com a mesma duração da janela principal e término até o início dela.

~~~json
{
  "start_at": "2026-12-12T00:00:00-03:00",
  "end_at": "2026-12-14T00:00:00-03:00",
  "rule_profile": "argos-v1"
}
~~~

Se `can_resume_collection` for verdadeiro, envie `{"resume_token":"TOKEN_RECEBIDO"}`. Depois que a coleta terminar, envie `{"resume_token":"TOKEN_RECEBIDO","candidate_offset":7}` substituindo `7` pelo `candidate_coverage.next_offset` devolvido. O token é opaco e sensível para fins operacionais. Tanto a consulta inicial quanto a retomada usam limites definidos no servidor.

| Campo de resposta | Significado |
| --- | --- |
| `coverage` | `status` e `reason` da coleta, escopo do índice, janelas alvo e de referência, progresso contínuo, intervalos e contadores. Intervalos são resumidos e contabilizados em `intervals_omitted` quando excedem a lista. |
| `can_resume_collection`, `resume_token`, `expires_at` | Possibilidade de continuar a coleta, token para continuar ou paginar os resultados e validade do estado. A busca de candidatos usa o resultado armazenado. |
| `candidates` | Grupos classificados com `pattern_id`, volume atual e de referência, organizações comprovadas, tickets sem organização, datas, sinais e evidências. |
| `candidate_coverage` | `pending` durante a coleta. Depois informa total de grupos, offset, quantidade retornada, candidatos omitidos após a página, evidências omitidas nos grupos retornados e próximo offset. |
| `candidates_provisional` | Indica que a classificação usou dados de uma coleta encerrada parcialmente. |
| `scan_requests`, `scan_retries`, `uncommitted_rows_this_call` | Contadores da chamada atual, separados do progresso persistido em `coverage`. |

`success` indica que a ferramenta produziu uma resposta válida. Consulte `coverage.status` para saber se a coleta terminou com cobertura completa. `truncated` indica candidatos adicionais após a página atual. Os motivos de interrupção incluem `page_limit`, `call_record_limit`, `window_record_limit`, `request_limit`, `deadline`, `rate_limit`, `cursor_cycle` e `invalid_records`. [Limites, classificação e retenção](spec-detection-v0.3.0.md)

## Ferramentas existentes

| Ferramenta | Argumentos específicos | Padrão |
| --- | --- | --- |
| `search_tickets` | `query`, sem filtro `type:`, e `search_mode` opcional (`search` ou `export`) | `summary` |
| `get_ticket` | `ticket_id`, `custom_field_ids`, `description_offset`, `fields`, `field_path`, `field_offset`, `field_limit` | `standard` |
| `get_ticket_comments` | `ticket_id`, `body_offset` | `summary` |
| `get_ticket_audits` | `ticket_id` | `summary` |
| `get_side_conversations` | `ticket_id` | `summary` |
| `get_side_conversation_events` | `ticket_id`, `side_conversation_id` | `summary` |
| `get_user` | `user_id` | `standard` |
| `get_organization` | `organization_id` | `standard` |
| `get_groups`, `get_ticket_fields`, `get_views` | Argumentos comuns de listagem | `summary` |
| `get_ticket_custom_fields` | `ticket_id`, `field_ids`, `resolve_names`, `value_offset`, `value_path`, `field_offset`, `field_limit` | `summary` |
| `health_check` | Nenhum | Estado da conexão |

Ferramentas de dados aceitam `detail_level`. Listagens aceitam `limit` de 1 a 100, com padrão 10, e `page_token`. `page_size` segue aceito como alias nas ferramentas que já o ofereciam. Uma continuação usa o mesmo recurso, consulta e limite inicial. Em campos personalizados, mantenha a seleção e a opção de incluir vazios, que corresponde a `full`. Os IDs são inteiros positivos. Selecione de 1 a 100 IDs por chamada.

## Campos por nível

| Recurso | `summary` | Campos adicionais em `standard` |
| --- | --- | --- |
| Chamado | `id`, `subject`, `status`, `priority`, `type`, `result_type`, `requester_id`, `assignee_id`, `organization_id`, `group_id`, `created_at`, `updated_at` | `description`, `tags`, `due_at`, `brand_id`, `custom_status_id`, `ticket_form_id`, `via`, `external_id` |
| Comentário | `id`, `author_id`, `public`, `created_at` | `body` ou `plain_body`, `audit_id` |
| Auditoria | `id`, `ticket_id`, `author_id`, `created_at` | `events`, `via` |
| Conversa paralela | `id`, `ticket_id`, `subject`, `state`, `created_at`, `updated_at` | `preview_text`, `message_added_at`, `state_updated_at` |
| Evento de conversa | `id`, `side_conversation_id`, `ticket_id`, `type`, `created_at` | `message` com ID, assunto e corpo, `actor` com ID e nome |
| Usuário | `id`, `name`, `role`, `active`, `organization_id` | `email`, `verified`, `suspended`, `time_zone`, `locale`, `tags` |
| Organização | `id`, `name`, `group_id` | `domain_names`, `details`, `notes`, `shared_tickets`, `shared_comments`, `tags` |
| Grupo | `id`, `name`, `default` | `description`, `is_public`, `created_at`, `updated_at` |
| Metadados de campo | `id`, `title`, `type`, `active` | `description`, `required`, `visible_in_portal`, `position`, `key` |
| Visualização | `id`, `title`, `active` | `description`, `position`, `restriction`, `updated_at` |
| Valor de campo | `id`, `value`, `name` se solicitado e disponível | Mesmos campos |

`full` inclui os demais campos disponíveis sujeitos a filtragem de credenciais e ao orçamento. Os níveis compactos omitem `null`, strings vazias, listas vazias e objetos vazios. `false`, zero e listas com valores são preservados. `get_ticket` inclui somente os campos personalizados escolhidos quando recebe `custom_field_ids`. Sem essa seleção, os campos personalizados ficam no modo `full` ou na ferramenta dedicada. `resolve_names` solicita títulos via uma leitura em lote. Um 403 desse endpoint gera erro e a consulta dos valores pode ser feita com `resolve_names=false`.

`next_description_offset` permite ler o próximo trecho da descrição com `description_offset`. Para corpos longos de comentários use `limit=1` e `standard` ou `full`, mantendo a página de origem ao passar `next_body_offset` como `body_offset`. Para texto de campo personalizado, selecione um único ID e use `next_value_offset` como `value_offset`. Os deslocamentos são em caracteres do texto após filtragem.

Use `fields` em `get_ticket` para projetar até 30 nomes na raiz sem precisar pedir `full`. A projeção informa `requested_fields` e `missing_fields`. Use `omitted_fields` para identificar nomes cortados, com até 32 nomes e `omitted_field_count` quando há omissões. No `full` implícito, `fields` é suprimido somente quando idêntico a `custom_fields`.

Para recuperar estruturas grandes, use `field_path` em `get_ticket` ou `value_path` com um único `field_ids` em `get_ticket_custom_fields`. Use chaves e índices no caminho. Se `data` trouxer `select_child: true`, acrescente o `key` correspondente ao caminho para obter o filho separadamente. Em objetos, um índice numérico também pode selecionar a posição da entrada. Passe `next_field_offset` em `field_offset` para continuar na mesma estrutura. `field_limit` limita entradas de listas e objetos, com padrão 10. O tamanho de trechos de texto é governado pelo orçamento. `field_path` e `value_path` usam o valor atual, após filtragem de credenciais.

Ao solicitar IDs explícitos, consulte `custom_field_status.requested_ids`, `found_ids`, `no_value_ids`, `missing_ids` e `omitted_by_budget_ids`. `found_ids` inclui os IDs sem valor. Valores `false`, `0` e listas com itens são preservados. Uma próxima página normal pode conter valores ainda não lidos, independentemente das omissões de tamanho.

## Contrato de retorno

- `success`, `duration_ms`, `request_count`, `cache_hits`, `truncated` e `warnings` descrevem todas as execuções. `http_status` e `http_duration_ms` aparecem quando observados. `detail_level` aparece em respostas de dados.
- `server_version` vem da distribuição instalada. `response_size_chars` e `response_size_bytes` medem o texto JSON compacto de `content[0].text`, incluindo os próprios campos de tamanho e excluindo a duplicação de `structuredContent` e o envelope do protocolo.
- `oauth_request_count`, `api_request_count` e `metadata_request_count` detalham tentativas reais. Metadados de títulos são um subconjunto de `api_request_count`. `cache_misses` e `cache_oversize` complementam `cache_hits`.
- `data` contém um registro. `items`, `returned_count`, `has_more` e `next_page_token` descrevem uma listagem. `total_matches` aparece quando há uma contagem utilizável do Zendesk, ou quando a ferramenta determina o total de valores personalizados. `reported_count` preserva a contagem quando disponível.
- `truncated` marca cortes de tamanho, registros adiados pelo orçamento ou o teto da busca. `fields_excluded_by_detail` e `custom_fields_not_selected` indicam projeção intencional. Uma página limitada normalmente usa `has_more`.
- `pagination_strategy` identifica o mecanismo utilizado. Na busca, `duplicate_count` informa quantos IDs foram removidos naquela página. `search_limit_exceeded` aparece na busca padrão quando o total é conhecido. O modo `export` usa cursor e omite `total_matches`.
- Erros trazem `success=false`, `error.code` e `error.message`, além do sinal MCP `isError=true`. Podem ocorrer erros locais sem código HTTP.

## Exemplos de chamadas

Os IDs abaixo são fictícios. Use parâmetros equivalentes na interface MCP ou em um cliente autorizado.

```json
{"name":"search_tickets","arguments":{"query":"status:open","limit":5}}
```

```json
{"name":"get_ticket","arguments":{"ticket_id":42,"detail_level":"standard","custom_field_ids":[8801]}}
```

```json
{"name":"get_ticket_custom_fields","arguments":{"ticket_id":42,"field_ids":[8801],"resolve_names":true}}
```

```json
{"name":"search_tickets","arguments":{"query":"status:open","limit":5,"search_mode":"export"}}
```

```json
{"name":"get_ticket","arguments":{"ticket_id":42,"field_path":["via","source"],"field_limit":3}}
```

```json
{"name":"get_ticket_comments","arguments":{"ticket_id":42,"limit":3,"detail_level":"standard"}}
```

Se a resposta da busca incluir `next_page_token`, passe-o como `page_token` junto da consulta e do modo originais. Preserve `limit=5` ou omita-o para reutilizar o tamanho original. Continue enquanto `has_more` for verdadeiro, mesmo que a página atual tenha menos de cinco itens após deduplicação. O cursor do export vence em uma hora. As duas estratégias leem o índice conforme ele muda e podem apresentar lacunas. [Detalhes do cursor e dos limites](https://developer.zendesk.com/api-reference/ticketing/ticket-management/search/#export-search-results)
