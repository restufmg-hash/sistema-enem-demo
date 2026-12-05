# Sistema ENEM — compatibilidade de endereços antigos

A demonstração estática foi encerrada por autorização do mantenedor em 05/12/2026. O aplicativo único está em **https://sistema-enem-restufmg.onrender.com/**.

O GitHub Pages existente mantém a página inicial, o leitor, os 56 endereços HTML antigos de questões e uma página 404 como encaminhamentos fixos para o aplicativo. O redirecionamento HTML funciona sem JavaScript e oferece um link manual. Parâmetros e fragmentos antigos não são incorporados ao destino; a política `no-referrer` evita enviar o endereço de origem ao aplicativo.

Não existe mais leitor, formulário de resposta ou execução de JavaScript neste site. O histórico Git anterior à descontinuação permanece preservado. Os arquivos JSON e as mídias estáticas antigas ficam disponíveis por compatibilidade com referências externas; não constituem o catálogo atual e não recebem novas publicações editoriais.

Rascunhos e primeiras respostas da antiga demonstração eram locais ao navegador. Esta mudança não lê, apaga, copia ou transfere esse armazenamento e não altera contas, tentativas ou dados no Sistema ENEM. Para salvar progresso no aplicativo, o estudante usa sua conta existente. O serviço gratuito pode demorar a iniciar após inatividade.

## Validação e manutenção

O workflow existente foi reduzido a testes de compatibilidade com a biblioteca padrão do Python, sem instalar Playwright, navegador ou dependências. Continua sem segredos, com permissões de leitura e execução automática somente enquanto o repositório for público. A publicação continua no GitHub Pages já configurado para `main` na raiz; não há novo serviço ou backend.

```sh
python -m unittest discover -s tests -p "test_*.py" -v
```

A validação de navegação é realizada nos portais do Maestri. Não introduzir Apps Script, API, armazenamento paralelo, billing ou publicação de gabaritos. Não adicionar conteúdo editorial neste repositório.

## Histórico e retorno

Último commit da aplicação anterior: `30094b47fde1fe4af5064cd3df60f7d1bb399e81`. Ele preserva o leitor e seus testes. Se necessário e autorizado, restaure os arquivos daquele commit com um novo commit normal, sem reescrever o histórico. O Sistema ENEM principal e seu deploy não são alterados por esta descontinuação.
