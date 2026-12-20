# Cliente Windows e publicação do executável

- Sempre que qualquer arquivo do cliente Windows em `windows_client/` for alterado, gere e valide um novo executável com `windows_client/build.ps1`.
- Para cada build validado, crie `downloads/BlackoutRadar-V<N>.exe` usando o próximo número V disponível (V1, V2, V3 e assim por diante) e crie o checksum correspondente `downloads/BlackoutRadar-V<N>.exe.sha256`. Nunca sobrescreva, renomeie ou exclua versões V anteriores.
- Nunca substitua, sobrescreva, renomeie ou exclua `downloads/BlackoutRadar.exe` nem seu checksum `downloads/BlackoutRadar.exe.sha256`. O aplicativo inicia com o Windows e esse executável pode estar em uso; por isso, toda alteração do cliente deve ser entregue somente como uma nova versão V numerada.
- Ao concluir a build, informe ao usuário o caminho e o número da nova versão criada e confirme que ela contém as alterações solicitadas e passou pelas verificações executadas. Se a build ou alguma verificação falhar, declare isso sem afirmar que a versão está validada.
- A rota da aplicação lê `RADAR_WINDOWS_CLIENT_PATH` quando configurada e, caso contrário, serve `downloads/BlackoutRadar.exe`. Preserve esse contrato: as versões V numeradas são artefatos locais para entrega e não substituem nem alteram o arquivo canônico servido pela rota.
- Faça essas alterações e builds localmente. Não altere produção nem faça redeploy sem solicitação explícita.
