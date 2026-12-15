# Changelog

## 0.3.0 — 2026-12-15

- Adiciona `scan_ticket_patterns` para consolidar janelas de tickets via Search Export, com o perfil inicial `argos-v1`.
- Persiste cobertura, retomada e paginação de candidatos em SQLite com limites de volume, retenção, requisições e prazo por chamada.
- Mantém as 13 ferramentas existentes e registra a nova ferramenta em stdio. [SPEC do Detection Engine](docs/spec-detection-v0.3.0.md) · [Benchmark sintético](docs/detection-benchmark.md)

## Em desenvolvimento

- Guias de instalação local para Kiro Crew, Codex, Claude Desktop e Claude Code.
- Limite de 16 MiB para respostas HTTP bem-sucedidas antes do processamento e opção `--no-env-file` para clientes que injetam as credenciais no subprocesso.

## 0.2.1 — 2026-12-10

- Busca com ordenação explícita, deduplicação por sequência de continuação e export por cursor opcional para consultas extensas.
- Normalização de aliases idênticos no chamado, estados dos campos personalizados e recuperação de valores por caminho.
- Versão instalada, tamanho do JSON, estratégia de paginação e métricas separadas de OAuth, API, metadados e cache.
- Testes de concorrência simulada na busca, cache, reinício completo via stdio, renovação OAuth e 403 estruturado.

## 0.2.0 — 2026-12-10

- Páginas limitadas a 10 itens por padrão e 100 por solicitação, com limite aplicado ao HTTP quando a rota oferece suporte.
- Projeções `summary`, `standard` e `full`, orçamento central de saída e recuperação de trechos com offsets.
- Nova ferramenta `get_ticket_custom_fields` com seleção de IDs e resolução opcional de títulos.
- Metadados de status, duração HTTP, duração da operação, quantidade de requisições, cache e erros MCP em formato consistente.
- Cache temporário em memória para dados de referência e testes reproduzíveis de volume.

## 0.1.0 — 2026-12-10

- Servidor stdio com 12 ferramentas, OAuth confidencial e cache em memória.
- Paginação conforme a rota, tratamento de rate limit e logs JSON em stderr.
- Exemplos para Codex, Kiro Crew e Kiro IDE, com testes simulados e integração opcional.
