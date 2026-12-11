# Diagnóstico operacional

| Sintoma | Verificação e ação |
| --- | --- |
| Ferramentas não aparecem | Confira a venv, o caminho do executável e a entrada stdio no cliente. Consulte stderr para o nome da variável inválida. Reinicie o processo MCP após atualizar. |
| Kiro Crew mostra `not probed` com `secret://` | O painel pulou a sondagem direta. Habilite o roteamento da entrada pelo gateway, reinicie o Crew e chame `health_check` em uma nova sessão do agente. Veja o [guia do Kiro Crew](kiro.md#aviso-not-probed-no-painel). |
| 400 ou erro local de parâmetros | Confira tipos, `limit` de 1 a 100, IDs e sintaxe da busca. `type:ticket` já é aplicado pelo servidor. |
| 401 | `oauth_rejected` aponta para a emissão. Confira cliente confidencial, escopo, subdomínio e injeção pelo gateway. `authentication` aponta para a leitura ainda recusada após renovar. Use `oauth_request_count` e `api_request_count` para separar as etapas. |
| 403 isolado | Confira o acesso do usuário OAuth ao chamado e ao recurso específico. Em conversas paralelas, teste com outro chamado autorizado e confirme o recurso na conta. Uma restrição de títulos de campo pode ser isolada chamando a ferramenta com `resolve_names=false`. |
| 404 | Confirme o ID, as permissões e se o recurso existe nessa conta. |
| 429 ou 5xx | Revise `request_count`, `http_duration_ms`, `duration_ms` e o stderr. Um `Retry-After` acima da espera configurada retorna erro sem nova tentativa. Considere espaçar chamadas e reduzir concorrência. |
| Resposta muito grande ou `truncated=true` | Use `summary` ou limite menor. Consulte `omitted_fields` e use `fields`, `field_path` ou `value_path` onde disponíveis. Confira `custom_field_status` para distinguir ausência, vazio e corte. |
| Busca com poucos itens ou acima de 1.000 | Confira `duplicate_count`, `has_more` e `search_limit_exceeded`. Continue com a mesma consulta enquanto houver token. Para superar o teto, comece outra busca com `search_mode: "export"`. |
| Continuação inválida | Reinicie a consulta quando a entrada tiver sido removida ou o processo reiniciado. Confira recurso, seleção de campos, consulta e limite originais. |
| Status HTTP ausente | Falhas antes de obter HTTP e acertos exclusivos de cache não trazem status. Compare `cache_hits` e `request_count`. |
| Grupos sem acertos de cache | Repita `get_groups` no mesmo processo, com o mesmo limite e dentro do TTL. `health_check` ignora o cache. Confira `cache_misses`, `cache_oversize` e se TTL ou capacidade foram definidos como zero. |
| Acerto de título com duas tentativas HTTP | A leitura do chamado é sempre feita. Compare `oauth_request_count`, `api_request_count` e `metadata_request_count` para identificar renovação, tentativas extras ou chamada de títulos. |
| Versão desatualizada no Crew | Confira o executável da entrada roteada, a versão instalada nessa venv e `server_version` em `health_check` após o reinício. |

Se receber `upstream_response_too_large`, reduza `limit` nas rotas com paginação no Zendesk. Para rotas que enviam um único objeto acima de 16 MiB, o cliente interrompe a leitura. Consulte o [contrato das ferramentas](tools.md) e a [referência de endpoints](api-reference.md). Evite colar corpos de chamados, cabeçalhos de autenticação ou segredos em relatórios de diagnóstico.
