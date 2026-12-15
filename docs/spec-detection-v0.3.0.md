# SPEC · Zendesk MCP 0.3.0

## Arquitetura

`scan_ticket_patterns` executa no mesmo servidor FastMCP stdio e usa a mesma instância de `ZendeskAPI`. O leitor interno de página reaproveita OAuth, renovação após `401`, redaction e validação de origem, rota e cursor. A varredura usa Search Export e consome os registros antes da projeção para o modelo. O orçamento por registro, a paginação pública e a continuação das ferramentas anteriores conservam o comportamento da v0.2.1.

- `detection/engine.py` normaliza os registros, aplica as regras aos fatos e seleciona evidências.
- `detection/profiles.py` define o perfil do mantenedor. A revisão inicial `argos-v1` contém vocabulário controlado, regras e limiares. Mudanças incompatíveis devem ganhar um novo ID. Uma assinatura da definição também bloqueia a retomada de dados criados com regras diferentes.
- `detection/scan.py` orquestra janelas, prazos, cobertura, retentativas e a resposta consolidada.
- `detection/state.py` controla o progresso e os resultados em SQLite, com transações por página.

O motor usa vocabulário permitido e regras determinísticas, sem chamadas a modelos. Termos fora do vocabulário são descartados antes da persistência. Sintomas com componentes conhecidos mas sem regra específica podem formar agrupamentos desconhecidos. Tickets sem assinatura entram nas contagens de cobertura. Assinaturas com um só ticket ficam fora dos grupos retornados. A ferramenta registra as organizações identificadas separadamente e conta os tickets sem organização identificada.

## Classificação

- `thematic_group` reúne dois ou mais tickets com a mesma assinatura. Recuperação de senha e solicitações administrativas rotineiras podem formar grupos dessa classe.
- `operational_anomaly` exige comparação com um intervalo anterior de mesma duração, cobertura completa em ambos, pelo menos três tickets do padrão na referência, cinco adicionais na janela atual e volume ao menos duas vezes maior. É uma regra operacional de comparação de contagens.
- `incident_candidate` exige pelo menos cinco tickets do mesmo padrão e duas organizações comprovadas na mesma faixa móvel de 30 minutos. Rotinas conhecidas ficam fora dessa classificação. O candidato é uma hipótese de triagem, sem confirmação de incidente ou causa técnica.

A ordenação prioriza candidatos, anomalias e grupos temáticos. Dentro da classe, prioriza casos fora da rotina, concentração e volume, com a assinatura como desempate. Até cinco IDs de evidência por grupo são escolhidos dando preferência à diversidade de organizações e à recência.

## Cobertura e estado local

A janela é subdividida em intervalos de até seis horas. As consultas usam a data de criação com início inclusivo e fim exclusivo. Os limites também são aplicados localmente aos registros retornados. Uma página é gravada com seus fatos deduplicáveis e a próxima posição em uma transação. `completed_through` avança apenas pela sequência contígua de intervalos concluídos. Uma página ausente ou com registros inválidos impede a conclusão daquele intervalo. As métricas distinguem duplicidades, linhas inválidas, linhas fora do intervalo, tickets sem assinatura e linhas recebidas que ficaram sem commit.

O token público referencia a varredura local. O cursor privado da página é reaproveitado por até 55 minutos. Quando vence ou é rejeitado com erro de cursor, a tentativa do subintervalo incompleto é descartada e esse subintervalo é relido desde o começo. Os subintervalos concluídos são preservados. Em sobreposições e reordenações, a consolidação mantém um fato por ID de ticket, com preferência pela atualização mais recente e desempate determinístico. Um ciclo de cursor ou o limite total encerra a coleta com cobertura parcial. Candidatos de uma coleta encerrada parcialmente são marcados como provisórios.

Mesmo completa, a cobertura representa o índice de busca visível ao OAuth. A API pode indexar tickets com atraso e o índice pode mudar entre páginas e varreduras. A ferramenta não garante um snapshot global. O consumidor pode repetir janelas sobrepostas para capturar dados que apareceram depois. [Zendesk Search Export](https://developer.zendesk.com/api-reference/ticketing/ticket-management/search/)

O banco `zendesk-mcp/scans.sqlite3` fica em `%LOCALAPPDATA%` no Windows. Em outros sistemas usa `XDG_STATE_HOME` ou `~/.local/state`. O prazo de retenção é 24 horas a partir da criação, com limpeza na chamada seguinte, até 64 varreduras e 64 MiB de páginas SQLite. O banco deve ficar no perfil da conta que executa o MCP. Uma concessão por varredura impede retomadas concorrentes e vence em 90 segundos se o processo encerrar abruptamente. Usos em outro host, com outro cliente OAuth, credencial ou escopo configurado, não conseguem retomar o mesmo token.

O banco conserva IDs de tickets, datas, pseudônimos de organizações com chave, assinaturas de vocabulário permitido, métricas, cursores privados temporários e os resultados consolidados. Credenciais, tokens OAuth, comentários, títulos integrais e payloads brutos ficam fora do banco. A paginação de candidatos usa o resultado local e não chama o Zendesk. A retenção exige acesso restrito ao perfil em que o banco está armazenado.

## Limites operacionais

Configure os valores no ambiente do processo MCP, sob controle do mantenedor.

| Variável | Padrão | Faixa |
| --- | ---: | --- |
| `ZENDESK_SCAN_SECONDS` | 20 s | 3–45 s |
| `ZENDESK_SCAN_PAGES` | 20 | 1–40 páginas por chamada |
| `ZENDESK_SCAN_REQUESTS` | 25 | 2–50 requisições HTTP por chamada, incluindo OAuth |
| `ZENDESK_SCAN_RETRIES` | 2 | 0–4 repetições HTTP por chamada, também sujeitas ao limite do transporte |
| `ZENDESK_SCAN_ROWS_PER_CALL` | 2.000 | 100–4.000 linhas |
| `ZENDESK_SCAN_ROWS_TOTAL` | 30.000 | 100–30.000 linhas somadas na janela e referência |
| `ZENDESK_SCAN_WINDOW_DAYS` | 7 | 1–31 dias por janela |
| `ZENDESK_SCAN_INTERVAL` | 0,75 s | 0,75–10 s entre tentativas de lote para o mesmo host, no mesmo banco |

Cada página solicita até 100 itens. O prazo monotônico inclui esperas e requisições e reserva um segundo para consolidar e montar a resposta. Operações síncronas locais de SQLite e consolidação são limitadas pelo volume, embora possam consumir a reserva em disco lento. O lote respeita `Retry-After`, incluindo entre chamadas que compartilham o banco. O tráfego das ferramentas anteriores e de outros consumidores ainda conta na cota upstream da conta. [Limites do Zendesk](https://developer.zendesk.com/api-reference/introduction/rate-limits/)

O tamanho de resposta do lote tem alvo de 6.000 bytes de dados antes das métricas e do envelope, com no máximo 12 agrupamentos por resposta. O limite de resposta é independente da cobertura de coleta. [Contrato e exemplos](tools.md#scan_ticket_patterns)

## Homologação e rollback

1. Prepare um ambiente separado com a distribuição v0.3.0 e execute `python -m pytest -m "not integration"`. A suíte valida a descoberta das 14 ferramentas via stdio e simula todas as leituras.
2. Em uma homologação autorizada, aponte a configuração específica do Argos para o executável da instalação isolada e confirme que o gateway reflete essa configuração. Em uma sessão nova, confirme a versão e a nova ferramenta. Selecione uma janela pequena, confirme o timeout real do cliente e compare as contagens com `search_tickets` em modo export na mesma janela. Repita com um atraso acumulado que exija retomada. Verifique pendências, deduplicação e recuperação de candidatos. Trate os resultados como evidências para triagem.
3. Se for necessário reverter, volte o comando do ambiente de homologação à instalação v0.2.1 e recarregue o servidor. Essa versão usa as 13 ferramentas originais e ignora o banco do Detection Engine. Retome a varredura de lote com v0.3.0 somente enquanto os tokens e perfis ainda forem válidos.
