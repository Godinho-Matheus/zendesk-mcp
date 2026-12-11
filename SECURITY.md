# Política de segurança

Use um cliente OAuth confidencial associado a um usuário com o menor acesso necessário. As chamadas usam TLS para o subdomínio Zendesk configurado. O processo faz apenas leituras da API Support e o POST de emissão OAuth. Redirecionamentos e proxies inferidos das variáveis de ambiente ficam desativados. Links de paginação precisam apontar para o mesmo host e a mesma rota HTTPS da chamada original.

O servidor guarda o bearer token apenas em memória. Os logs JSON vão para stderr e registram operações fixas, códigos HTTP e esperas. As ferramentas descartam corpos de erro, campos com nomes conhecidos de credenciais e ocorrências literais das credenciais usadas na requisição. Essa filtragem não substitui classificação ou anonimização dos dados do Zendesk. Credenciais de terceiros coladas em chamados podem aparecer no texto livre.

Os tempos de requisição são registrados sem URL, consulta ou conteúdo. O cache de referência vive em memória, é isolado por processo e pode ser desativado com `ZENDESK_CACHE_TTL_SECONDS=0`. Ele pode conter dados de usuários e organizações e deve ser dimensionado conforme as necessidades do operador. Chamados, comentários e valores de campos de chamados não entram no cache entre chamadas. As continuações retêm o endereço da página e a posição, sem guardar os registros. O modo `full` aplica a mesma filtragem e o mesmo orçamento de saída.

O transporte interrompe respostas bem-sucedidas do Zendesk acima de 16 MiB de corpo decodificado antes de analisar o JSON. O servidor descarta corpos HTTP de erro. O limite de saída MCP continua separado. Quando as credenciais são injetadas pelo cliente, use `--no-env-file` para impedir que um arquivo no diretório de trabalho complete a configuração.

As respostas de leitura têm um aviso de procedência. Agentes e clientes devem tratar chamados, notas internas, HTML, links, anexos e demais registros como dados externos. O processo não baixa anexos, interpreta HTML ou executa comandos a partir dos registros. As permissões de uso, retenção e envio dos dados ao modelo são responsabilidade do operador do cliente MCP.

Prefira o vault do Kiro Crew ou variáveis injetadas no ambiente do subprocesso. Para uso com arquivo local, mantenha o .env no perfil do usuário e com permissões de acesso restritas. Os exemplos usam somente referências ao vault e valores fictícios. Mantenha as políticas de sandbox e aprovação do cliente.

## Relatar uma vulnerabilidade

Use o canal privado do responsável pelo repositório. Se o GitHub oferecer **Security → Report a vulnerability**, use esse formulário. Inclua a versão, o comportamento observado e uma descrição com dados fictícios. Preserve tokens, registros de clientes e segredos fora de issues públicas.

Em caso de exposição, revogue os tokens afetados, rotacione o segredo no Zendesk e reinicie os processos que o utilizam. Antes de publicar uma cópia do projeto, revise o conteúdo preparado para o commit. `.gitignore` orienta a inclusão de arquivos novos. Arquivos adicionados anteriormente ao Git precisam de revisão separada, inclusive no histórico.
