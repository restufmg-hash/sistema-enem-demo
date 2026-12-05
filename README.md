## Regra operacional — sem Apps Script e sem backend duplicado (04/12/2026)

A Demo pública é uma demonstração estática. **Não usar Google Apps Script**, endpoints `script.google.com`, projetos/deployments `.gs` ou Google Sheets como backend de tentativas. Não criar backend ou armazenamento paralelo para duplicar o Sistema ENEM.

O backend/API existente do Sistema ENEM é a única implementação de tentativas e correção. A Demo só poderá enviar respostas quando houver um endpoint público seguro já existente e suportado; nunca usar o endereço privado/Tailscale do ambiente QA nem inventar uma URL. Enquanto essa condição não existir, a Demo mantém a resposta somente no navegador e informa isso claramente, sem alegar persistência ou correção no servidor. Catálogo e mídias públicas existentes são preservados.

# Sistema ENEM — demonstração pública

Este repositório contém páginas HTML, scripts, catálogo e recursos estáticos usados pela demonstração pública do Sistema ENEM. Não é a fonte editorial de verdade e não substitui o controle privado de aprovação, revisão e gabarito. A integração de novas questões exige validação editorial e publicação explicitamente autorizada.

O aplicativo autenticado está em **[Sistema ENEM no Render](https://sistema-enem-restufmg.onrender.com/)**. Os links do catálogo e do leitor encaminham o estudante para esse endereço, independente do computador do operador. As respostas dadas nesta demonstração continuam locais; para gravar no banco, use sua conta no aplicativo. O plano gratuito pode demorar a iniciar após inatividade.

## Ordem operacional — 20/11/2026

Por decisão do mantenedor, **não haverá desenvolvimento, processamento de provas/questões, testes ou execução de agentes no GitHub Codespaces**. As alterações autorizadas são preparadas fora do Codespaces e sincronizadas pelo GitHub com revisão de diff e integração segura. A mera existência de código publicado ou HTTP 200 não comprova que uma tentativa do aluno tenha sido gravada e recuperada no servidor.

## Manutenção e publicação

- Preservar URLs e aliases antigos, identidade completa da questão, mídia e revisão; não republicar candidatos não aprovados.
- Nunca incluir gabarito antecipado, credenciais, tokens, dados pessoais ou recibos identificáveis de alunos no catálogo, nos arquivos JavaScript ou nos commits públicos.
- Conferir o conteúdo efetivamente distribuído, links, assets, comportamento de tentativa e readback do servidor em ambiente autorizado antes de declarar uma entrega funcional.
- Integrar apenas alterações verificadas. Não modificar frentes editoriais paralelas nem encerrar PRs de conteúdo por uma atualização documental.

Este README documenta a operação, sem afirmar que testes de navegação, persistência ou deploy foram executados nesta atualização.


## Regressão automática e execução local

O workflow `Demo regression` reutiliza `tests/test_mobile_reading_playwright.py` em pushes e PRs que alterem a aplicação, dados, mídias ou testes, além do acionamento manual. Usa Chromium em um servidor temporário de loopback; os testes bloqueiam POSTs e origens externas e verificam a ausência de gabaritos nos modelos públicos. Não acessa contas, banco ou produção e não implanta páginas. A publicação existente do GitHub Pages continua separada.

O job possui somente leitura, não recebe segredos, não mantém credenciais de checkout e usa ações fixadas por commit. Só executa enquanto o repositório for público, em executor Linux padrão do serviço GitHub Actions já utilizado; não cria serviços ou agendadores e não publica artefatos de teste nem mantém cache do Actions. Política de custo conferida em 04/12/2026: [GitHub Actions — billing and usage](https://docs.github.com/en/actions/concepts/billing-and-usage).

Para reproduzir com Python 3.13:

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python tests/test_mobile_reading_playwright.py
```

As dependências de desenvolvimento ficam fixadas em `requirements-dev.txt`. No Linux, a instalação inicial do navegador pode exigir `python -m playwright install --with-deps chromium`, como no CI. Para readback autorizado da Demo publicada, o mesmo teste aceita `--base-url`; esse modo não é usado pelo workflow automático.
