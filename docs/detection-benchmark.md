# Benchmark sintético do Detection Engine

Comparação da revisão `9560574` da v0.2.1 usando `search_tickets` em modo export, com `scan_ticket_patterns` da v0.3.0. Os dois percursos usam os mesmos tickets e o mesmo transporte HTTP simulado. Cada cenário recebe um `429` fabricado e uma retentativa. O lote busca todos os candidatos omitidos da primeira resposta para comparar os volumes acumulados.

| Tickets | Chamadas MCP 0.2.1 → 0.3.0 | HTTP 0.2.1 → 0.3.0 | Bytes acumulados 0.2.1 → 0.3.0 | Maior resposta em bytes 0.2.1 → 0.3.0 |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 4 → 4 | 6 → 3 | 62.400 → 42.928 | 17.364 → 11.892 |
| 1.000 | 40 → 6 | 42 → 12 | 627.254 → 63.954 | 17.422 → 11.702 |
| 5.000 | 200 → 8 | 202 → 52 | 3.145.370 → 70.656 | 17.422 → 11.780 |
| 10.000 | 400 → 10 | 402 → 102 | 6.293.018 → 77.072 | 17.422 → 11.802 |
| 13.000 | 520 → 12 | 522 → 132 | 8.187.596 → 83.922 | 17.422 → 11.864 |

| Tickets | Tempo em segundos 0.2.1 → 0.3.0 | Pico Python em bytes 0.2.1 → 0.3.0 | Grupos detectados | Candidatos a incidente | Grupos omitidos na primeira resposta do lote |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 0,277 → 0,249 | 927.980 → 756.274 | 27 | 2 | 20 |
| 1.000 | 1,985 → 0,667 | 2.151.483 → 1.305.195 | 32 | 2 | 26 |
| 5.000 | 14,423 → 3,183 | 11.097.494 → 2.171.528 | 32 | 2 | 26 |
| 10.000 | 29,195 → 6,759 | 21.632.417 → 3.832.538 | 32 | 2 | 26 |
| 13.000 | 31,799 → 8,117 | 25.302.369 → 4.859.014 | 32 | 2 | 26 |

Todas as execuções processaram o total esperado de tickets, com cobertura completa no simulador. Para cada volume, o resultado consolidado foi idêntico entre as chamadas retomadas e uma varredura única com limites de teste ampliados. Na v0.2.1, o mesmo motor foi aplicado fora do servidor aos dados devolvidos ao consumidor. Assim, a contagem de grupos mede a qualidade de classificação com os mesmos critérios. Os cinco conjuntos tiveram zero falsos positivos e um falso negativo proposital por conjunto, um sintoma rotulado fora do vocabulário do perfil.

Os bytes incluem `content` e `structuredContent`, sem o framing JSON-RPC. O pico é de alocações Python segundo `tracemalloc` durante o percurso MCP, com coleta de itens pelo consumidor na v0.2.1. A fixture já estava carregada. O tempo inclui o processamento instrumentado e o SQLite, com esperas HTTP substituídas por relógio simulado. Os resultados medem o volume de dados e o trabalho local, sem estimar consumo de tokens, créditos ou latência do Zendesk em produção.

Para reproduzir na instalação de desenvolvimento, execute `python scripts/benchmark_detection.py --output resultados.json`. O script arquiva a revisão de referência em um diretório temporário e usa OAuth e rotas de busca fictícios.
