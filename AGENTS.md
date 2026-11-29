# Commit e push automáticos deste projeto

- Ao concluir uma tarefa solicitada pelo usuário que altere código, testes, configurações ou outros arquivos versionáveis deste projeto, faça automaticamente o full push commit, sem pedir confirmação adicional. Uma instrução explícita do usuário para não fazer commit ou push prevalece.
- Antes do commit, revise o `git status` e as diferenças, inclua todas as alterações pertinentes e execute as verificações aplicáveis. Não versione credenciais, arquivos `.env`, bancos de dados, logs, dependências instaladas nem artefatos temporários.
- Crie uma mensagem de commit específica para as alterações realizadas. Confira a situação da branch remota, integre eventuais mudanças sem sobrescrever trabalho alheio e faça o push para `origin` da branch em uso; em `main`, publique em `origin/main`.
- Nunca use `--force`, `--no-verify` ou equivalentes sem pedido explícito. Se uma verificação, o commit ou o push falhar, não contorne a falha: informe o erro exato e deixe claro o que não foi publicado.
