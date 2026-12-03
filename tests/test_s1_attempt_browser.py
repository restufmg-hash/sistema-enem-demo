"""Smoke de navegador isolado da PR S1. Nunca acessa Apps Script real.

Execute fora do Codespaces, com Playwright Python/Chromium disponíveis:
    python tests/test_s1_attempt_browser.py
Todas as chamadas externas são abortadas; o endpoint de tentativas é simulado.
"""
import hashlib
import json
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
assert (ROOT / "questao.html").is_file(), "questao.html ausente"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        # Endpoint local intencionalmente lento; nunca acessa Google.
        if self.path != "/__qa_hang":
            self.send_error(405)
            return
        size = int(self.headers.get("Content-Length", "0"))
        self.server.hanging_posts.append(self.rfile.read(size))
        time.sleep(0.7)
        try:
            self.send_response(503)
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


catalog = {"items": [{
    "id": "q133",
    "question_id": "enem:2024:regular_nacional:d2:q133",
    "numero_oficial": 133,
    "ano": 2024,
    # Metadado hostil somente de QA: jamais deve virar HTML executavel.
    "prova": 'ENEM <img src="data:,invalid" onerror="window.__catalogXssTriggered=true">',
    "pagina": 15,
    "area": "CN",
    "fonte": "INEP",
    "sha256_imagem": "C2D6B61FC1ED6B1AAB505BCD98310752DD1CE3EBBD17AFD120BACD600CA89861",
    "imagem": "assets/imagem-ficticia.png",
    "data": "data/q133.json",
    "occurrence": {
        "ano": 2024, "dia": 2, "caderno": "cdamarelo",
        "cor": "amarelo", "idioma": None, "numero_oficial": 133,
    },
}]}
alternativas = {
    "question_id": "enem:2024:regular_nacional:d2:q133",
    "options": [
        {"label": letter, "text": "Alternativa ficticia " + letter}
        for letter in "ABCDE"
    ],
}
question_id = catalog["items"][0]["question_id"]
# Reaproveitar PNG INEP público já existente como fixture local:
# o cenário de QA não deve depender de URLs fictícias com HTTP 404.
fixture_png = (ROOT / "assets" /
               "enem2025_d1_cdazul_q016_enunciado_p09_direita.png").read_bytes()
assert fixture_png.startswith(b"\x89PNG\r\n\x1a\n")
fixture_sha = hashlib.sha256(fixture_png).hexdigest().upper()
# Segundo PNG valido diferente: antes do gate SHA, o navegador exibiria a
# imagem de outra questao e permitiria enviar A-E com o enunciado trocado.
wrong_png = (ROOT / "assets" / "enem2024_d2_cdamarelo_q091_integral.png").read_bytes()
assert wrong_png.startswith(b"\x89PNG\r\n\x1a\n")
assert hashlib.sha256(wrong_png).hexdigest().upper() != fixture_sha
catalog["items"][0]["sha256_imagem"] = fixture_sha
nonce_key = "sistema_enem_attempt_" + question_id
first_key = "sistema_enem_primeira_" + question_id


def test_viewport(browser, url, viewport):
    posts, errors, external = [], [], []
    context = browser.new_context(viewport=viewport)
    page = context.new_page()
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def allow_local(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    # Fail closed: no actual external traffic, including the production Apps Script.
    page.route("**/*", allow_local)
    page.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript",
        body='window.SISTEMA_ENEM_API = "https://example.invalid/exec";',
    ))
    page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
    page.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))

    def fake_post(route):
        assert route.request.method == "POST"
        payload = json.loads(route.request.post_data)
        posts.append(payload)
        body = (
            {"error": "not_found"}
            if len(posts) == 1
            else {
                "persisted": True, "correct": False, "official_status": "valid",
                "question_id": payload["question_id"],
                "client_attempt_id": payload["client_attempt_id"],
                "attempt_receipt": "123e4567-e89b-12d3-a456-426614174000",
            }
        )
        route.fulfill(json=body)

    page.route("https://example.invalid/exec", fake_post)

    try:
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        # Long SHA-256 in the public-source footer must wrap on narrow screens.
        # Before the CSS fix, the 390px mobile layout expanded to 443px.
        layout = page.evaluate("""() => ({
            scrollWidth: document.documentElement.scrollWidth,
            viewportWidth: document.documentElement.clientWidth,
            footerScroll: document.getElementById('fonte').scrollWidth,
            footerWidth: document.getElementById('fonte').clientWidth
        })""")
        assert layout["scrollWidth"] <= viewport["width"], layout
        assert layout["footerScroll"] <= layout["footerWidth"] + 1, layout
        # O metadado perigoso deve aparecer como texto, nao como imagem/script.
        assert page.locator("#meta img, #meta svg, #meta script").count() == 0
        assert page.evaluate("window.__catalogXssTriggered === true") is False
        assert "<img src=" in page.locator("#meta").inner_text()
        page.locator('input[name="alternativa"][value="A"]').check()
        page.locator('input[name="confianca"][value="3"]').check()
        page.locator('button[type="submit"]').click()
        page.get_by_text("Não foi possível confirmar a gravação", exact=False).wait_for()
        assert len(posts) == 1, posts
        first_nonce = posts[0]["client_attempt_id"]
        state = page.evaluate(
            "([nonce, first]) => ({nonce: sessionStorage.getItem(nonce), "
            "first: localStorage.getItem(first)})", [nonce_key, first_key]
        )
        assert state == {"nonce": first_nonce, "first": None}, state

        # Depois de uma resposta HTTP incerta, o payload pode ja ter sido gravado.
        # O estudante deve enxergar a alternativa original sem poder troca-la.
        assert page.locator('input[name="alternativa"][value="A"]').is_checked()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert page.locator('input[name="confianca"][value="4"]').is_disabled()
        assert page.locator('button[type="submit"]').is_enabled()
        page.get_by_text("Sua alternativa e confiança permanecem bloqueadas", exact=False).wait_for()
        assert len(posts) == 1, posts

        # Novo carregamento no mesmo contexto mantém nonce, sessão e payload.
        page.reload(wait_until="networkidle")
        assert page.locator('input[name="alternativa"][value="A"]').is_checked()
        assert page.locator('input[name="confianca"][value="3"]').is_checked()
        page.get_by_text("Envio anterior sem confirmação", exact=False).wait_for()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert page.locator('input[name="confianca"][value="4"]').is_disabled()
        assert page.locator('button[type="submit"]').is_enabled()
        assert len(posts) == 1, "Reload nao deve iniciar POST"
        page.locator('button[type="submit"]').click()
        page.get_by_text("Resposta registrada no servidor. Incorreta.", exact=False).wait_for()
        assert len(posts) == 2 and posts[1] == posts[0], posts
        final = page.evaluate(
            "([nonce, first]) => ({nonce: sessionStorage.getItem(nonce), "
            "first: localStorage.getItem(first)})", [nonce_key, first_key]
        )
        assert final == {"nonce": None, "first": "A"}, final
        # Browser real: recibo confirmado desativa o botao e evita outro POST
        # acidental na mesma tela. A recarga e a acao explicita para nova tentativa.
        assert page.locator('button[type="submit"]').is_disabled()
        assert page.locator('input[name="alternativa"]').first.is_disabled()
        assert page.locator('input[name="confianca"]').first.is_disabled()
        page.get_by_text("Para iniciar outra tentativa, recarregue a questão.", exact=False).wait_for()
        page.locator("#form-resposta").dispatch_event("submit")
        page.get_by_text("Esta tentativa já foi registrada no servidor.", exact=False).wait_for()
        assert len(posts) == 2, posts

        # Identidade explicita desconhecida: nunca selecionar outra questao.
        page.goto(
            url + "/questao.html?id=inexistente&ano=2024&dia=2&numero=133",
            wait_until="networkidle",
        )
        page.get_by_text("Identificador de questão não encontrado", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert len(posts) == 2

        # Identidade conhecida com filtros contraditorios: negar o formulario.
        page.goto(url + "/questao.html?id=q133&ano=2025&numero=133", wait_until="networkidle")
        page.get_by_text("não correspondem à mesma questão", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert len(posts) == 2

        # Parametros invalidos, ambiguos ou repetidos falham antes da selecao.
        for query in [
            "?ano=abc&dia=2&numero=133",
            "?id=q133&ano=0",
            "?ano=2024&ano=2025&numero=133",
            "?numero=133&n=134",
            "?caderno=cdamarelo&caderno=cdazul&numero=133",
            "?cor=amarelo&cor=azul&numero=133",
            "?idioma=en&idioma=es&numero=133",
            "?id=&ano=2024&dia=2&numero=133",
        ]:
            page.goto(url + "/questao.html" + query, wait_until="networkidle")
            page.get_by_text("Filtros de ocorrência inválidos", exact=False).wait_for()
            assert page.locator("#form-resposta").is_hidden()
            assert len(posts) == 2

        # Um alias em string nao e uma lista: .includes() seria substring
        # e poderia selecionar outra questao por ID aproximado.
        page.unroute("**/catalogo.json")
        bad_alias_catalog = {"items": [{
            **catalog["items"][0], "aliases": "alias-q132-extended",
        }]}
        page.route("**/catalogo.json", lambda route: route.fulfill(
            json=bad_alias_catalog))
        page.goto(url + "/questao.html?id=q132", wait_until="networkidle")
        page.get_by_text("Identificador de questão não encontrado", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert len(posts) == 2

        # Alias valido em lista completa conserva a selecao explicita.
        page.unroute("**/catalogo.json")
        good_alias_catalog = {"items": [{
            **catalog["items"][0], "aliases": ["alias-q133-completo"],
        }]}
        page.route("**/catalogo.json", lambda route: route.fulfill(
            json=good_alias_catalog))
        page.goto(url + "/questao.html?id=alias-q133-completo", wait_until="networkidle")
        assert page.locator("#form-resposta").is_visible()
        assert len(posts) == 2
        page.unroute("**/catalogo.json")
        page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))

        # Ausencia de ambos os filtros e id: sem escolha arbitraria.
        page.goto(url + "/questao.html", wait_until="networkidle")
        page.get_by_text("Informe o identificador ou os filtros", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()

        # Fallback sem id permanece possivel se a ocorrencia for inequivoca.
        page.goto(
            url + "/questao.html?ano=2024&dia=2&caderno=cdamarelo&numero=133",
            wait_until="networkidle",
        )
        page.locator('input[name="alternativa"][value="A"]').wait_for()
        assert page.locator("#form-resposta").is_visible()
        assert len(posts) == 2

        # Resposta local alterada jamais pode misturar alternativas de outro ID.
        page.unroute("**/data/q133.json")
        data_mock = {
            "question_id": "enem:2024:regular_nacional:d2:q132",
            "options": alternativas["options"],
        }
        page.route("**/data/q133.json", lambda route: route.fulfill(json=data_mock))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Alternativas incompatíveis", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert len(posts) == 2

        # Mesmo ID, mas alternativas repetidas: nao habilitar submissao.
        data_mock = {
            "question_id": question_id,
            "options": [
                {"label": letter, "text": "Alternativa ficticia"}
                for letter in "AABDE"
            ],
        }
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Alternativas incompatíveis", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert len(posts) == 2

        # Rotulos diferentes mas fora de ordem e texto A-E em branco tambem
        # tornam a questao ilegivel/incompleta. Negar POST em tela de estudante.
        for malformed in [
            [{"label": label, "text": "Texto disponivel"} for label in "BACDE"],
            [{"label": label, "text": " " if label == "C" else "Texto disponivel"}
             for label in "ABCDE"],
        ]:
            data_mock = {"question_id": question_id, "options": malformed}
            page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
            page.get_by_text("Alternativas incompatíveis", exact=False).wait_for()
            assert page.locator("#form-resposta").is_hidden()
            assert len(posts) == 2

        # Nao permitir fetch remoto indicado por metadados do catalogo.
        page.unroute("**/catalogo.json")
        outside_catalog = {"items": [{
            **catalog["items"][0],
            "data": "https://example.invalid/private.json",
        }]}
        page.route("**/catalogo.json", lambda route: route.fulfill(json=outside_catalog))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Referências de arquivos", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert len(posts) == 2

        # Restaurar fixtures locais para testar IDs corrompidos no browser real.
        page.unroute("**/catalogo.json")
        page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
        page.unroute("**/data/q133.json")
        page.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
        page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=fixture_png))

        # Uma sessao antiga em formato de formula nao deve sair em POST.
        page.evaluate("""() => localStorage.setItem(
            'sistema_enem_anon_session', '=HYPERLINK(foo)'
        )""")
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.locator('input[name="alternativa"][value="A"]').check()
        page.locator('input[name="confianca"][value="3"]').check()
        page.locator('button[type="submit"]').click()
        page.get_by_text("sessão anônima", exact=False).wait_for()
        assert len(posts) == 2

        # Nao descartar nonce nem payload pendente quando o ID foi corrompido.
        page.evaluate("""(nonceKey) => {
            localStorage.setItem('sistema_enem_anon_session',
                'offline-safe-session-12345678');
            sessionStorage.setItem(nonceKey, '=IMPORTXML(foo)');
            sessionStorage.setItem(nonceKey + '_payload',
                'PAYLOAD_PENDENTE_INTACTO');
        }""", nonce_key)
        page.reload(wait_until="networkidle")
        page.locator('input[name="alternativa"][value="A"]').check()
        page.locator('input[name="confianca"][value="3"]').check()
        page.locator('button[type="submit"]').click()
        page.get_by_text("Identificador de tentativa local inválido", exact=False).wait_for()
        stored = page.evaluate("""(nonceKey) => [
            sessionStorage.getItem(nonceKey),
            sessionStorage.getItem(nonceKey + '_payload')
        ]""", nonce_key)
        assert stored == ["=IMPORTXML(foo)", "PAYLOAD_PENDENTE_INTACTO"], stored
        assert len(posts) == 2

        # Payload órfão (sem nonce) não pode gerar UUID novo nem duplicar POST.
        page.evaluate("""(nonceKey) => {
            sessionStorage.removeItem(nonceKey);
            sessionStorage.setItem(nonceKey + '_payload',
                'PAYLOAD_PENDENTE_INTACTO');
        }""", nonce_key)
        page.reload(wait_until="networkidle")
        page.locator('input[name="alternativa"][value="A"]').check()
        page.locator('input[name="confianca"][value="3"]').check()
        page.locator('button[type="submit"]').click()
        page.get_by_text("envio pendente sem identificador local", exact=False).wait_for()
        stored = page.evaluate("""(nonceKey) => [
            sessionStorage.getItem(nonceKey),
            sessionStorage.getItem(nonceKey + '_payload')
        ]""", nonce_key)
        assert stored == [None, "PAYLOAD_PENDENTE_INTACTO"], stored
        assert len(posts) == 2

        # Malformed catalog must fail closed with a useful visible error;
        # previously null/items object or null row caused uncaught TypeError.
        page.unroute("**/catalogo.json")
        invalid_catalogs = [None, {}, {"items": {}}, {"items": [None]},
                            {"items": ["q133"]}, {"items": [{}]}]
        for broken in invalid_catalogs:
            # Playwright passa Request ao segundo parametro de um callback com
            # dois args; usar um closure com callback de um unico argumento.
            def handler_for(payload):
                def serve(route):
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps(payload))
                return serve
            page.route("**/catalogo.json", handler_for(broken))
            page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
            page.get_by_text("Catálogo público inválido", exact=False).wait_for()
            assert page.locator("#form-resposta").is_hidden()
            assert page.locator("#figura").is_hidden()
            assert len(posts) == 2, "invalid catalog must never POST"
            page.unroute("**/catalogo.json")
        # An empty, structurally valid catalog still reports unknown question.
        page.route("**/catalogo.json", lambda route: route.fulfill(
            status=200, content_type="application/json", body='{"items":[]}'))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Identificador de questão não encontrado", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert len(posts) == 2
        page.unroute("**/catalogo.json")

        # A failure status can still carry a syntactically valid JSON body.
        # Neither catalog nor alternative GETs may allow a form when HTTP 503.
        page.route("**/catalogo.json", lambda route: route.fulfill(
            status=503, content_type="application/json",
            body=json.dumps(catalog)))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Não foi possível carregar o catálogo público", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert page.locator("#figura").is_hidden()
        assert len(posts) == 2
        page.unroute("**/catalogo.json")
        page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
        page.unroute("**/data/q133.json")
        page.route("**/data/q133.json", lambda route: route.fulfill(
            status=503, content_type="application/json",
            body=json.dumps(alternativas)))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Não foi possível carregar as alternativas", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert page.locator("#figura").is_hidden()
        assert len(posts) == 2
        page.unroute("**/data/q133.json")
        page.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))

        # Sem o enunciado oficial nao se deve habilitar resposta; antes havia
        # form com alternativas mesmo quando a imagem respondia HTTP 404.
        page.unroute("**/assets/imagem-ficticia.png")
        page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
            status=404, content_type="image/png", body=b""))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Não foi possível carregar a imagem oficial", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert page.locator("#figura").is_hidden()
        assert len(posts) == 2
        page.unroute("**/assets/imagem-ficticia.png")
        page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=fixture_png))

        # Uma imagem de texto-base opcional inválida também torna a questão
        # incompleta, mesmo que o PNG principal seja válido.
        page.unroute("**/catalogo.json")
        page.route("**/catalogo.json", lambda route: route.fulfill(json={
            "items": [{**catalog["items"][0],
                       "imagem_texto": "assets/texto-ficticio.png",
                       "sha256_imagem_texto": hashlib.sha256(b"not-a-png").hexdigest().upper()}]}))
        page.route("**/assets/texto-ficticio.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=b"not-a-png"))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Não foi possível carregar a imagem oficial", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert page.locator("#figura_texto").is_hidden()
        assert len(posts) == 2
        page.unroute("**/assets/texto-ficticio.png")
        page.unroute("**/catalogo.json")
        page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))

        # Imagem alternativa ainda pode ser PNG valido, mas de OUTRA questao;
        # hash declarado do ativo INEP tem de corresponder aos bytes exibidos.
        page.unroute("**/assets/imagem-ficticia.png")
        page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=wrong_png))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Não foi possível confirmar a integridade da imagem oficial", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert page.locator("#figura").is_hidden()
        assert len(posts) == 2
        page.unroute("**/assets/imagem-ficticia.png")
        page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=fixture_png))
        page.unroute("**/catalogo.json")
        page.route("**/catalogo.json", lambda route: route.fulfill(json={
            "items": [{**catalog["items"][0],
                       "imagem_texto": "assets/texto-ficticio.png",
                       "sha256_imagem_texto": fixture_sha}]}))
        page.route("**/assets/texto-ficticio.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=wrong_png))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.get_by_text("Não foi possível confirmar a integridade da imagem oficial", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert page.locator("#figura_texto").is_hidden()
        assert len(posts) == 2
        page.unroute("**/assets/texto-ficticio.png")
        page.unroute("**/catalogo.json")
        page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))

        # Regressao de carregamento que nunca termina: simular um decode()
        # pendente para sempre em navegador real, sem esperar 15 segundos no QA.
        # A mesma regra cobre enunciado e texto-base com um unico prazo.
        page.add_init_script("""(() => {
            const decode = HTMLImageElement.prototype.decode;
            HTMLImageElement.prototype.decode = function(...args) {
                const target = new URLSearchParams(location.search).get('qaHangImage');
                if (this.id === target) return new Promise(() => {});
                return decode.apply(this, args);
            };
            const originalTimeout = window.setTimeout.bind(window);
            window.setTimeout = (callback, ms, ...args) =>
                originalTimeout(callback, ms === 15000 ? 120 : ms, ...args);
        })();""")
        page.goto(url + "/questao.html?id=q133&qaHangImage=enunciado",
                  wait_until="networkidle")
        page.get_by_text("O carregamento da imagem oficial demorou demais", exact=False).wait_for(timeout=2500)
        assert page.locator("#form-resposta").is_hidden()
        assert page.locator("#figura").is_hidden()
        assert len(posts) == 2
        page.unroute("**/catalogo.json")
        page.route("**/catalogo.json", lambda route: route.fulfill(json={
            "items": [{**catalog["items"][0],
                       "imagem_texto": "assets/texto-ficticio.png",
                       "sha256_imagem_texto": fixture_sha}]}))
        page.route("**/assets/texto-ficticio.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=fixture_png))
        page.goto(url + "/questao.html?id=q133&qaHangImage=enunciado_texto",
                  wait_until="networkidle")
        page.get_by_text("O carregamento da imagem oficial demorou demais", exact=False).wait_for(timeout=2500)
        assert page.locator("#form-resposta").is_hidden()
        assert page.locator("#figura_texto").is_hidden()
        assert len(posts) == 2
        page.unroute("**/assets/texto-ficticio.png")
        page.unroute("**/catalogo.json")

        assert not errors, errors
        assert not external, external  # No unrecognized / real network calls.
        print(
            "S1_BROWSER_PASS",
            f"viewport={viewport['width']}x{viewport['height']}",
            "HTTP200_ERROR_BLOCKED",
            "RETRY_NONCE_STABLE",
            "FIRST_ANSWER_AFTER_CONFIRMATION",
            "EXPLICIT_ID_FAIL_CLOSED",
            "ALIAS_EXACT_LIST_ONLY",
            "INVALID_NUMERIC_FILTER_FAIL_CLOSED",
            "DUPLICATE_TEXTUAL_FILTER_FAIL_CLOSED",
            "OPTIONS_IDENTITY_FAIL_CLOSED",
            "OPTIONS_ORDER_AND_BLANK_TEXT_FAIL_CLOSED_NO_POST",
            "EXTERNAL_RESOURCE_FAIL_CLOSED",
            "INVALID_LOCAL_ID_FAIL_CLOSED",
            "ORPHANED_PAYLOAD_FAIL_CLOSED",
            "CATALOG_SCHEMA_FAIL_CLOSED_NO_POST",
            "GET_HTTP_503_CATALOG_AND_ALTERNATIVES_BLOCKED_NO_POST",
            "OFFICIAL_IMAGE_AND_TEXT_BASE_DECODE_FAIL_CLOSED_NO_POST",
            "IMAGE_DECODE_DEADLINE_NO_POST_BOTH_IMAGES",
            "IMAGE_SHA256_MAIN_AND_TEXT_FAIL_CLOSED_NO_POST",
            "EXTERNAL_REQUESTS=0",
            "JS_ERRORS=0",
        )
    finally:
        context.close()


def test_bfcache_pagehide(browser, url, viewport):
    # Evento do ciclo de vida no Chromium real. BFCache informa persisted=True;
    # os objetos Blob usados pelo enunciado precisam sobreviver a esse evento.
    posts, errors, external = [], [], []
    context = browser.new_context(viewport=viewport)
    page = context.new_page()
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    page.route("**/*", local_only)
    page.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript", body='window.SISTEMA_ENEM_API = "";'))
    page.route("**/catalogo.json", lambda route: route.fulfill(json={
        "items": [{**catalog["items"][0],
                   "imagem_texto": "assets/texto-ficticio.png",
                   "sha256_imagem_texto": fixture_sha}]}))
    page.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    page.route("**/assets/texto-ficticio.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    page.add_init_script("""(() => {
      window.__qaRevokedBlobs = [];
      const originalRevoke = URL.revokeObjectURL.bind(URL);
      URL.revokeObjectURL = (u) => {
        window.__qaRevokedBlobs.push(u);
        return originalRevoke(u);
      };
    })();""")
    try:
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        assert page.locator("#form-resposta").is_visible()
        assert page.locator("#figura").is_visible()
        assert page.locator("#figura_texto").is_visible()
        assert page.locator("#enunciado").evaluate(
            "el => el.complete && el.naturalWidth > 0 && el.src.startsWith('blob:')")
        assert page.locator("#enunciado_texto").evaluate(
            "el => el.complete && el.naturalWidth > 0 && el.src.startsWith('blob:')")
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}))")
        assert page.evaluate("window.__qaRevokedBlobs.length") == 0,             "BFCache must not revoke verified PNG Blob URLs"
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
        assert page.locator("#enunciado").evaluate("el => el.complete && el.naturalWidth > 0")
        assert page.locator("#enunciado_texto").evaluate("el => el.complete && el.naturalWidth > 0")
        assert page.locator("#form-resposta").is_visible()
        assert len(posts) == 0
        page.screenshot(path=str(ROOT.parent / (
            "pr79_bfcache_preview_" + str(viewport["width"]) + "_wdB6BEC0.png")),
            full_page=True)
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: false}))")
        assert page.evaluate("window.__qaRevokedBlobs.length") == 2,             "Final unload must revoke both official verified Blob URLs"
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: false}))")
        assert page.evaluate("window.__qaRevokedBlobs.length") == 2,             "Double unload must not revoke twice"
        assert not errors, errors
        assert not external, external
        print("S1_BROWSER_BFCACHE_PASS",
              f"viewport={viewport['width']}x{viewport['height']}",
              "PAGEHIDE_PERSISTED_PRESERVES_OFFICIAL_AND_TEXT_PNG",
              "PAGESHOW_IMAGES_STILL_DECODED",
              "FINAL_PAGEHIDE_REVOKES_TWO_ONCE",
              "EXTRA_POSTS=0 EXTERNAL_REQUESTS=0 JS_ERRORS=0")
    finally:
        context.close()


def test_local_multitab_first_answer(browser, url, viewport):
    # Três abas do mesmo navegador partilham o localStorage. Uma delas perde
    # deliberadamente o evento storage, exercitando o reread antes de gravar.
    errors, external, posts = [], [], []
    context = browser.new_context(viewport=viewport)

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    context.route("**/*", local_only)
    context.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript", body='window.SISTEMA_ENEM_API = "";'))
    context.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
    context.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    context.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    first, synced, missed = [context.new_page() for _ in range(3)]
    for page in (first, synced, missed):
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: posts.append(req.url)
                if req.method == "POST" else None)
    missed.add_init_script("""(() => {
        const original = window.addEventListener;
        window.addEventListener = function(type, listener, ...opts) {
            if (type === 'storage') return;  // simulate a missed event
            return original.call(this, type, listener, ...opts);
        };
    })();""")
    try:
        for page in (first, synced, missed):
            page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
            assert page.locator("#form-resposta").is_visible()
        first.locator('input[name="alternativa"][value="A"]').check()
        first.locator('#form-resposta button[type="submit"]').click()
        first.get_by_text("Primeira resposta A guardada apenas neste navegador", exact=False).wait_for()
        assert first.evaluate("(key) => localStorage.getItem(key)", first_key) == "A"
        # Recebimento real do storage event em outra aba sincroniza a tela.
        synced.get_by_text("Primeira resposta A guardada apenas neste navegador", exact=False).wait_for(timeout=4000)
        assert synced.locator('input[name="alternativa"][value="A"]').is_checked()
        assert synced.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert synced.locator('#form-resposta button[type="submit"]').is_disabled()
        # Mesmo que o evento entre abas nao seja entregue, o submit consulta
        # novamente o valor persistido em vez de sobrescrever com B.
        assert missed.locator('input[name="alternativa"][value="B"]').is_enabled()
        missed.locator('input[name="alternativa"][value="B"]').check()
        missed.locator('#form-resposta button[type="submit"]').click()
        missed.get_by_text("Primeira resposta A guardada apenas neste navegador", exact=False).wait_for()
        assert missed.locator('input[name="alternativa"][value="A"]').is_checked()
        assert missed.locator('input[name="alternativa"][value="B"]').is_disabled()
        for page in (first, synced, missed):
            assert page.evaluate("(key) => localStorage.getItem(key)", first_key) == "A"
        assert not posts, posts
        assert not errors, errors
        assert not external, external
        synced.screenshot(path=str(ROOT.parent / (
            "pr79_multitab_first_" + str(viewport["width"]) + "_wdE587F5.png")),
            full_page=True)
        print("S1_BROWSER_MULTITAB_FIRST_PASS",
              f"viewport={viewport['width']}x{viewport['height']}",
              "STORAGE_EVENT_SYNC", "MISSED_EVENT_READBACK_PRESERVES_A",
              "EXTRA_POSTS=0 EXTERNAL_REQUESTS=0 JS_ERRORS=0")
    finally:
        context.close()


def test_web_locks_simultaneous_first(browser, url, viewport):
    # O primeiro submit ocupa o Web Lock e fica suspenso ANTES de gravar A.
    # A segunda aba tenta B em paralelo e deve aguardar, sem criar registro.
    # Ao liberar A, ambas exibem a primeira escolha A, com formulario fechado.
    errors, external, posts = [], [], []
    context = browser.new_context(viewport=viewport)

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    context.route("**/*", local_only)
    context.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript", body='window.SISTEMA_ENEM_API = "";'))
    context.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
    context.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    context.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    first, competing = [context.new_page() for _ in range(2)]
    for page in (first, competing):
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: posts.append(req.url)
                if req.method == "POST" else None)
    first.add_init_script("""(() => {
      const manager = navigator.locks;
      if (!manager || !manager.request) {
        window.__qaLockPatched = false;
        return;
      }
      const nativeRequest = manager.request.bind(manager);
      manager.request = (name, options, cb) => nativeRequest(name, options,
        async (lock) => {
          window.__qaLockAcquired = true;
          await new Promise(resolve => { window.__qaReleaseLock = resolve; });
          return cb(lock);
        });
      window.__qaLockPatched = true;
    })();""")
    try:
        for page in (first, competing):
            page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
            assert page.locator("#form-resposta").is_visible()
            assert page.evaluate("typeof navigator.locks?.request === 'function'")
        assert first.evaluate("window.__qaLockPatched === true")
        first.locator('input[name="alternativa"][value="A"]').check()
        first.locator('#form-resposta button[type="submit"]').click()
        first.wait_for_function("window.__qaLockAcquired === true", timeout=3500)
        assert first.locator('#form-resposta button[type="submit"]').is_disabled()
        assert first.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert first.locator('input[name="confianca"][value="2"]').is_disabled()
        assert first.get_by_text("Aguardando bloqueio seguro", exact=False).is_visible()
        competing.locator('input[name="alternativa"][value="B"]').check()
        competing.locator('#form-resposta button[type="submit"]').click()
        competing.get_by_text("Aguardando bloqueio seguro", exact=False).wait_for()
        assert competing.locator('#form-resposta button[type="submit"]').is_disabled()
        assert competing.locator('input[name="alternativa"][value="A"]').is_disabled()
        assert competing.locator('input[name="confianca"][value="2"]').is_disabled()
        assert first.evaluate("(key) => localStorage.getItem(key)", first_key) is None
        assert competing.evaluate("(key) => localStorage.getItem(key)", first_key) is None
        statuses = None
        for _ in range(15):
            statuses = competing.evaluate("""async () => {
              const locks = await navigator.locks.query();
              return { held: locks.held.map(x => x.name),
                       pending: locks.pending.map(x => x.name) };
            }""")
            if statuses["held"] and statuses["pending"]:
                break
            competing.wait_for_timeout(40)
        expected = "sistema_enem_primeira_" + question_id
        assert expected in statuses["held"], statuses
        assert expected in statuses["pending"], statuses
        assert not posts, posts
        first.evaluate("window.__qaReleaseLock()")
        for page in (first, competing):
            page.get_by_text("Primeira resposta A guardada apenas neste navegador", exact=False).wait_for()
            assert page.locator('input[name="alternativa"][value="A"]').is_checked()
            assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
            assert page.locator('#form-resposta button[type="submit"]').is_disabled()
            assert page.evaluate("(key) => localStorage.getItem(key)", first_key) == "A"
        assert not posts, posts
        assert not errors, errors
        assert not external, external
        competing.screenshot(path=str(ROOT.parent / (
            "pr79_web_locks_atomic_" + str(viewport["width"]) + "_wd34D8.png")),
            full_page=True)
        print("S1_BROWSER_WEB_LOCKS_PASS",
              f"viewport={viewport['width']}x{viewport['height']}",
              "HELD_AND_PENDING_SAME_CANONICAL_LOCK",
              "COMPETING_FIRST_ANSWER_A_WINS_OVER_B",
              "STORAGE_BEFORE_RELEASE_EMPTY",
              "EXTRA_POSTS=0 EXTERNAL_REQUESTS=0 JS_ERRORS=0")
    finally:
        context.close()



def test_web_locks_wait_timeout(browser, url, viewport):
    # Chrome nativo: lock detido por aba cooperante, espera com AbortSignal.
    # Com o prazo vencido nao deve gravar A nem deixar o botao bloqueado.
    errors, external, posts = [], [], []
    context = browser.new_context(viewport=viewport)

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    context.route("**/*", local_only)
    context.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript", body='window.SISTEMA_ENEM_API = "";'))
    context.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
    context.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    context.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    holder, waiting = [context.new_page() for _ in range(2)]
    for page in (holder, waiting):
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: posts.append(req.url)
                if req.method == "POST" else None)
    waiting.add_init_script("""(() => {
      const original = window.setTimeout.bind(window);
      window.setTimeout = (cb, ms, ...args) =>
        original(cb, ms === 12000 ? 350 : ms, ...args);
    })();""")
    try:
        for page in (holder, waiting):
            page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
            assert page.locator("#form-resposta").is_visible()
        holder.evaluate("""() => {
          const name = 'sistema_enem_primeira_enem:2024:regular_nacional:d2:q133';
          navigator.locks.request(name, {mode:'exclusive'}, async () => {
            window.__qaHeld = true;
            await new Promise(resolve => { window.__qaUnlock = resolve; });
          });
          return true;
        }""")
        holder.wait_for_function("window.__qaHeld === true", timeout=3000)
        waiting.locator('input[name="alternativa"][value="A"]').check()
        waiting.locator('#form-resposta button[type="submit"]').click()
        waiting.locator('input[name="alternativa"][value="B"]').wait_for(state="attached")
        assert waiting.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert waiting.locator('input[name="confianca"][value="2"]').is_disabled()
        waiting.get_by_text("O bloqueio seguro demorou demais", exact=False).wait_for(timeout=3000)
        assert waiting.locator('#form-resposta button[type="submit"]').is_enabled()
        assert waiting.locator('input[name="alternativa"][value="B"]').is_enabled()
        assert waiting.locator('input[name="confianca"][value="2"]').is_enabled()
        assert waiting.evaluate("(key) => localStorage.getItem(key)", first_key) is None
        held = waiting.evaluate("""async () => {
          const state = await navigator.locks.query();
          return {held:state.held.map(x => x.name),
                  pending:state.pending.map(x => x.name)};
        }""")
        assert "sistema_enem_primeira_" + question_id in held["held"], held
        assert "sistema_enem_primeira_" + question_id not in held["pending"], held
        assert not posts and not external and not errors, (posts, external, errors)
        waiting.screenshot(path=str(ROOT.parent / (
            "pr79_lock_timeout_" + str(viewport["width"]) + "_wd77D4.png")),
            full_page=True)
        holder.evaluate("window.__qaUnlock()")
        waiting.locator('#form-resposta button[type="submit"]').click()
        waiting.get_by_text("Primeira resposta A guardada apenas neste navegador",
                            exact=False).wait_for(timeout=3000)
        assert waiting.evaluate("(key) => localStorage.getItem(key)", first_key) == "A"
        assert not posts and not external and not errors, (posts, external, errors)
        print("S1_BROWSER_LOCK_TIMEOUT_PASS",
              f"viewport={viewport['width']}x{viewport['height']}",
              "ABORT_REMOVED_PENDING_LOCK", "NO_WRITE_BEFORE_RETRY",
              "FIRST_ANSWER_A_ONLY", "POST=0 EXTERNAL=0 JS_ERRORS=0")
    finally:
        context.close()



def test_web_locks_storage_vs_abort(browser, url, viewport):
    # Eventual falha do lock jamais substitui recibo local de outra aba.
    # A escrita externa aqui simula uma versao legada que nao usa Web Locks.
    errors, posts, external = [], [], []
    context = browser.new_context(viewport=viewport)

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    context.route("**/*", local_only)
    context.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript", body='window.SISTEMA_ENEM_API = "";'))
    context.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
    context.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    context.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    holder, waiting = [context.new_page() for _ in range(2)]
    for page in (holder, waiting):
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: posts.append(req.url)
                if req.method == "POST" else None)
    waiting.add_init_script("""(() => {
      const original = window.setTimeout.bind(window);
      window.setTimeout = (cb, ms, ...args) =>
        original(cb, ms === 12000 ? 500 : ms, ...args);
    })();""")
    try:
        for page in (holder, waiting):
            page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
            assert page.locator("#form-resposta").is_visible()
        holder.evaluate("""() => {
          const key = 'sistema_enem_primeira_enem:2024:regular_nacional:d2:q133';
          navigator.locks.request(key, { mode: 'exclusive' }, async () => {
            window.__qaHeld = true;
            await new Promise(resolve => { window.__qaUnlock = resolve; });
          });
        }""")
        holder.wait_for_function("window.__qaHeld === true", timeout=3000)
        waiting.locator('input[name="alternativa"][value="B"]').check()
        waiting.locator('#form-resposta button[type="submit"]').click()
        waiting.get_by_text("Aguardando bloqueio seguro", exact=False).wait_for()
        assert waiting.locator('input[name="alternativa"][value="A"]').is_disabled()
        # Evento de storage pode chegar enquanto o lock requisitado aguarda.
        holder.evaluate("(key) => localStorage.setItem(key, 'A')", first_key)
        waiting.get_by_text("Primeira resposta A guardada apenas neste navegador",
                            exact=False).wait_for(timeout=3000)
        waiting.wait_for_timeout(750)  # Falha tardia de espera: prazo QA 500ms.
        assert "Primeira resposta A guardada apenas neste navegador" in (
            waiting.locator("#resultado").inner_text())
        assert waiting.locator('input[name="alternativa"][value="A"]').is_checked()
        assert waiting.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert waiting.locator('#form-resposta button[type="submit"]').is_disabled()
        assert waiting.evaluate("(key) => localStorage.getItem(key)", first_key) == "A"
        lock_state = waiting.evaluate("""async () => {
            const state = await navigator.locks.query();
            return { pending: state.pending.map(item => item.name) };
        }""")
        assert first_key not in lock_state["pending"], lock_state
        assert not posts and not external and not errors, (posts, external, errors)
        waiting.screenshot(path=str(ROOT.parent / (
            "pr79_storage_timeout_reconcile_" +
            str(viewport["width"]) + "_wdBA7F.png")), full_page=True)
        holder.evaluate("window.__qaUnlock()")
        print("S1_BROWSER_STORAGE_ABORT_RECONCILED_PASS",
              f"viewport={viewport['width']}x{viewport['height']}",
              "FIRST_A_PRESERVED", "LOCK_ABORT_CONFIRMED",
              "POST=0 EXTERNAL=0 JS_ERRORS=0")
    finally:
        context.close()


def test_local_first_answer(browser, url, viewport):
    # Teste independente: evitar reutilizar dezenas de navegacoes do QA geral.
    # Chromium/Playwright no Windows pode esgotar o buffer de sockets no final
    # da bateria longa. Executar este cenario isolado em seu proprio processo.
    posts, errors, external = [], [], []
    context = browser.new_context(viewport=viewport)
    page = context.new_page()
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    page.route("**/*", local_only)
    page.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript", body='window.SISTEMA_ENEM_API = "";'))
    page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
    page.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    try:
        # O caminho visivel na Demo sem API so grava a PRIMEIRA alternativa
        # localmente: nao pode afirmar nova resposta quando o estudante troca
        # de A para B, inclusive apos recarregar com registro preexistente.
        page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
        page.unroute("**/config.js")
        page.route("**/config.js", lambda route: route.fulfill(
            content_type="text/javascript", body='window.SISTEMA_ENEM_API = "";'))
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.evaluate("(key) => localStorage.removeItem(key)", first_key)
        page.reload(wait_until="networkidle")
        assert page.locator("#form-resposta").is_visible()
        page.locator('input[name="alternativa"][value="A"]').check()
        page.locator('#form-resposta button[type="submit"]').click()
        page.get_by_text("Primeira resposta A guardada apenas neste navegador", exact=False).wait_for()
        assert page.evaluate("(key) => localStorage.getItem(key)", first_key) == "A"
        assert page.locator('#form-resposta button[type="submit"]').is_disabled()
        assert all(page.locator('input[name="alternativa"]').evaluate_all(
            '(nodes) => nodes.map(n => n.disabled)'))
        assert all(page.locator('input[name="confianca"]').evaluate_all(
            '(nodes) => nodes.map(n => n.disabled)'))
        assert len(posts) == 0
        page.reload(wait_until="networkidle")
        assert page.locator('input[name="alternativa"][value="A"]').is_checked()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        page.get_by_text("Primeira resposta A guardada apenas neste navegador", exact=False).wait_for()
        # Submissao artificial nao pode criar uma falsa nova "primeira" resposta.
        page.evaluate("""() => {
            const a = document.querySelector('input[name="alternativa"][value="A"]');
            const b = document.querySelector('input[name="alternativa"][value="B"]');
            a.checked = false;
            b.checked = true;
            document.getElementById('form-resposta').dispatchEvent(
              new Event('submit', { bubbles: true, cancelable: true }));
        }""")
        assert page.evaluate("(key) => localStorage.getItem(key)", first_key) == "A"
        assert page.locator('input[name="alternativa"][value="A"]').is_checked()
        page.get_by_text("Primeira resposta A guardada apenas neste navegador", exact=False).wait_for()
        assert len(posts) == 0
        # Se o storage contem uma letra que nao e A-E, negar toda resposta.
        page.evaluate("(key) => localStorage.setItem(key, 'G')", first_key)
        page.reload(wait_until="networkidle")
        page.get_by_text("Resposta local inválida", exact=False).wait_for()
        assert page.locator("#form-resposta").is_hidden()
        assert len(posts) == 0
        page.evaluate("(key) => localStorage.removeItem(key)", first_key)

        assert not errors, errors
        assert not external, external
        print("S1_BROWSER_LOCAL_ONLY_PASS",
              f"viewport={viewport['width']}x{viewport['height']}",
              "LOCAL_FIRST_ANSWER_IMMUTABLE_AFTER_RELOAD",
              "CORRUPTED_STORED_ANSWER_BLOCKED",
              "EXTRA_POSTS=0 EXTERNAL_REQUESTS=0 JS_ERRORS=0")
    finally:
        context.close()


def test_timeout_local(browser, url, server):
    # Exercita AbortController no Chromium real sem esperar 20 segundos;
    # o servidor de teste atrasa 700 ms e a janela de QA expira em 450 ms.
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    errors, external = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()

    page.route("**/*", local_only)
    page.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript",
        body=f'window.SISTEMA_ENEM_API = "{url}/__qa_hang";',
    ))
    page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
    page.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    page.add_init_script("""(() => {
        const original = window.setTimeout.bind(window);
        window.setTimeout = (callback, ms, ...args) =>
            original(callback, ms === 20000 ? 450 : ms, ...args);
    })();""")
    before = len(server.hanging_posts)
    try:
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.locator('input[name="alternativa"][value="A"]').check()
        page.locator('input[name="confianca"][value="3"]').check()
        page.locator('button[type="submit"]').click()
        # Enquanto o servidor nao responde, as alternativas e a confianca nao podem
        # mudar visualmente para uma resposta diferente daquela enviada.
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert page.locator('input[name="confianca"][value="4"]').is_disabled()
        page.get_by_text("Não foi possível confirmar a gravação", exact=False).wait_for(
            timeout=3000)
        assert len(server.hanging_posts) == before + 1, "POST local não iniciado"
        assert page.locator('button[type="submit"]').is_enabled()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert page.locator('input[name="confianca"][value="4"]').is_disabled()
        page.get_by_text("Sua alternativa e confiança permanecem bloqueadas", exact=False).wait_for()
        stored = page.evaluate("""(key) => [
            sessionStorage.getItem(key),
            sessionStorage.getItem(key + '_payload'),
            localStorage.getItem('sistema_enem_primeira_' +
                'enem:2024:regular_nacional:d2:q133')
        ]""", nonce_key)
        assert stored[0] and stored[1] and stored[2] is None, stored
        # Recarregar deve restaurar a identidade e travar os controles: o aluno
        # apenas repete exatamente a tentativa potencialmente ja persistida.
        page.reload(wait_until="networkidle")
        assert page.locator('input[name="alternativa"][value="A"]').is_checked()
        assert page.locator('input[name="confianca"][value="3"]').is_checked()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert page.locator('input[name="confianca"][value="4"]').is_disabled()
        assert page.locator('button[type="submit"]').is_enabled()
        page.get_by_text("Sua seleção foi restaurada e bloqueada", exact=False).wait_for()
        assert len(server.hanging_posts) == before + 1
        # BUG REPRODUZIDO: ao recarregar a pagina com POST incerto, a memoria
        # anterior era descartada. Se o storage mudasse depois da restauracao,
        # um novo clique criava outro nonce e duplicava a tentativa. Bloquear.
        page.evaluate("""(key) => {
            sessionStorage.removeItem(key);
            sessionStorage.removeItem(key + '_payload');
        }""", nonce_key)
        page.locator('button[type="submit"]').click()
        page.get_by_text("O armazenamento local da tentativa foi alterado ou apagado", exact=False).wait_for()
        assert len(server.hanging_posts) == before + 1, "reload+perda nao pode gerar outro POST"
        assert page.locator('button[type="submit"]').is_enabled()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        # Repor o estado original e verificar que o replay legitimo continua
        # possivel, com o mesmissimo nonce/payload apos recarga.
        page.evaluate("""(args) => {
            const [key, nonce, signature] = args;
            sessionStorage.setItem(key, nonce);
            sessionStorage.setItem(key + '_payload', signature);
        }""", [nonce_key, stored[0], stored[1]])
        # Validar falha de armazenamento apos uma nova tentativa incerta nesta
        # mesma pagina: nunca criar um nonce diferente nem efetuar outro POST.
        page.locator('button[type="submit"]').click()
        page.get_by_text("Não foi possível confirmar a gravação", exact=False).wait_for(
            timeout=3000)
        assert len(server.hanging_posts) == before + 2
        page.evaluate("""(key) => {
            sessionStorage.removeItem(key);
            sessionStorage.removeItem(key + '_payload');
        }""", nonce_key)
        page.locator('button[type="submit"]').click()
        page.get_by_text("O armazenamento local da tentativa foi alterado ou apagado", exact=False).wait_for()
        assert len(server.hanging_posts) == before + 2
        assert page.locator('button[type="submit"]').is_enabled()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        assert not external, external
        assert not errors, errors
        print("S1_BROWSER_TIMEOUT_PASS CHROMIUM_ABORT_CONTROLLER "
              "NONCE_AND_PAYLOAD_RETAINED SELECTION_LOCKED_DURING_RETRY "
              "RELOAD_RESTORED_SELECTION_LOCKED POST_RELOAD_STORAGE_LOSS_BLOCKED REPLAY_ORIGINAL_ID_STABLE LOST_STORAGE_BLOCKED EXTRA_POSTS=0 EXTERNAL_REQUESTS=0 JS_ERRORS=0")
    finally:
        context.close()


def test_timeout_without_abortcontroller(browser, url, mode):
    """Chrome real: sem AbortController ou JSON preso, replay conserva nonce."""
    assert mode in ("stuck_fetch", "stuck_json")
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    errors, external = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def local_only(route):
        if route.request.method == "GET" and route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append((route.request.method, route.request.url))
            route.abort()

    page.route("**/*", local_only)
    page.route("**/config.js", lambda route: route.fulfill(
        content_type="text/javascript",
        body='window.SISTEMA_ENEM_API = "https://example.invalid/exec";',
    ))
    page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
    page.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
    page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
        status=200, content_type="image/png", body=fixture_png))
    script = """(() => {
      const realFetch = window.fetch.bind(window);
      const timeout = window.setTimeout.bind(window);
      window.setTimeout = (cb, ms, ...args) =>
          timeout(cb, ms === 20000 ? 250 : ms, ...args);
      window.AbortController = undefined;
      window.__qaPosts = [];
      const mode = "QA_MODE";
      window.fetch = (url, init) => {
        if (!init || init.method !== "POST") return realFetch(url, init);
        const payload = JSON.parse(init.body);
        window.__qaPosts.push(payload);
        if (window.__qaPosts.length === 1) {
          if (mode === "stuck_fetch") return new Promise(() => {});
          return Promise.resolve({
            ok: true, status: 200, json: () => new Promise(() => {}),
          });
        }
        return Promise.resolve({
          ok: true, status: 200,
          json: async () => ({
            persisted: true, question_id: payload.question_id,
            client_attempt_id: payload.client_attempt_id,
            attempt_receipt: "123e4567-e89b-12d3-a456-426614174000",
            official_status: "valid", correct: false,
          }),
        });
      };
    })();""".replace("QA_MODE", mode)
    page.add_init_script(script)
    try:
        page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
        page.locator('input[name="alternativa"][value="A"]').check()
        page.locator('input[name="confianca"][value="3"]').check()
        page.locator('button[type="submit"]').click()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        page.get_by_text("Não foi possível confirmar a gravação", exact=False).wait_for(
            timeout=4500)
        assert page.locator('button[type="submit"]').is_enabled()
        assert page.locator('input[name="alternativa"][value="B"]').is_disabled()
        stored = page.evaluate("""(key) => [
            sessionStorage.getItem(key),
            sessionStorage.getItem(key + '_payload')
        ]""", nonce_key)
        assert stored[0] and stored[1], stored
        page.locator('button[type="submit"]').click()
        page.get_by_text("Resposta registrada no servidor", exact=False).wait_for(
            timeout=4500)
        posts = page.evaluate("window.__qaPosts")
        assert len(posts) == 2 and posts[0] == posts[1], posts
        assert posts[0]["client_attempt_id"] == stored[0]
        assert page.locator('button[type="submit"]').is_disabled()
        assert page.evaluate("(key) => sessionStorage.getItem(key)", nonce_key) is None
        assert not external, external
        assert not errors, errors
        print("S1_BROWSER_NO_ABORT_PASS MODE=" + mode +
              " 390x844 JSON_OR_FETCH_TIMEOUT_RECOVERED "
              "NONCE_STABLE_REPLAY_IDEMPOTENT POST_MOCKED_ONLY "
              "EXTERNAL_REQUESTS=0 JS_ERRORS=0")
    finally:
        context.close()


def test_optional_official_answer(browser, url, viewport):
    # Testar UX da mensagem com um backend ficticio: jamais chama Apps Script.
    for official_answer, expected_correct in [("B", False), ("A", True)]:
        posts, errors, external = [], [], []
        context = browser.new_context(viewport=viewport)
        page = context.new_page()
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        def only_loopback(route):
            if route.request.url.startswith(url + "/"):
                route.continue_()
            else:
                external.append(route.request.url)
                route.abort()
        page.route("**/*", only_loopback)
        page.route("**/config.js", lambda route: route.fulfill(
            content_type="text/javascript",
            body='window.SISTEMA_ENEM_API = "https://example.invalid/exec";'))
        page.route("**/catalogo.json", lambda route: route.fulfill(json=catalog))
        page.route("**/data/q133.json", lambda route: route.fulfill(json=alternativas))
        page.route("**/assets/imagem-ficticia.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=fixture_png))
        def fake_post(route):
            assert route.request.method == "POST"
            payload = json.loads(route.request.post_data)
            posts.append(payload)
            route.fulfill(json={
                "persisted": True, "official_status": "valid",
                "correct": True, "official_answer": official_answer,
                "question_id": payload["question_id"],
                "client_attempt_id": payload["client_attempt_id"],
                "attempt_receipt": "123e4567-e89b-12d3-a456-426614174000",
            })
        page.route("https://example.invalid/exec", fake_post)
        try:
            page.goto(url + "/questao.html?id=q133", wait_until="networkidle")
            page.locator('input[name="alternativa"][value="A"]').check()
            page.locator('input[name="confianca"][value="3"]').check()
            page.locator('button[type="submit"]').click()
            page.get_by_text("Resposta registrada no servidor", exact=False).wait_for()
            result = page.locator("#resultado").inner_text()
            assert len(posts) == 1, posts
            assert page.locator('button[type="submit"]').is_disabled()
            if expected_correct:
                assert "Correta!" in result, result
            else:
                assert "Correta!" not in result and "Incorreta" not in result, result
            width = page.evaluate("document.documentElement.scrollWidth")
            assert width <= viewport["width"], (width, viewport)
            assert not external, external
            assert not errors, errors
        finally:
            context.close()
    print("S1_BROWSER_OPTIONAL_ANSWER_PASS viewport="
          + str(viewport["width"]) + "x" + str(viewport["height"])
          + " INVALID_FEEDBACK_NEUTRAL VALID_FEEDBACK_CORRECT "
          + "POSTS_MOCKED_ONLY EXTERNAL_REQUESTS=0 JS_ERRORS=0")


def main():
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(QuietHandler, directory=str(ROOT))
    )
    server.hanging_posts = []
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = "http://127.0.0.1:" + str(server.server_address[1])
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                for viewport in [
                    {"width": 390, "height": 844},
                    {"width": 1280, "height": 800},
                ]:
                    if "--no-abort-timeout-only" in sys.argv:
                        continue
                    if "--optional-answer-only" in sys.argv:
                        test_optional_official_answer(browser, url, viewport)
                    elif "--storage-abort-only" in sys.argv:
                        test_web_locks_storage_vs_abort(browser, url, viewport)
                    elif "--lock-timeout-only" in sys.argv:
                        test_web_locks_wait_timeout(browser, url, viewport)
                    elif "--web-locks-only" in sys.argv:
                        test_web_locks_simultaneous_first(browser, url, viewport)
                    elif "--multitab-only" in sys.argv:
                        test_local_multitab_first_answer(browser, url, viewport)
                    elif "--bfcache-only" in sys.argv:
                        test_bfcache_pagehide(browser, url, viewport)
                    elif "--local-only" in sys.argv:
                        test_local_first_answer(browser, url, viewport)
                    else:
                        test_viewport(browser, url, viewport)
                        test_optional_official_answer(browser, url, viewport)
                if "--no-abort-timeout-only" in sys.argv:
                    for mode in ("stuck_fetch", "stuck_json"):
                        test_timeout_without_abortcontroller(browser, url, mode)
                if not any(flag in sys.argv for flag in (
                        "--local-only", "--bfcache-only", "--multitab-only",
                        "--web-locks-only", "--lock-timeout-only",
                        "--storage-abort-only", "--optional-answer-only",
                        "--no-abort-timeout-only")):
                    test_timeout_local(browser, url, server)
                    for mode in ("stuck_fetch", "stuck_json"):
                        test_timeout_without_abortcontroller(browser, url, mode)
            finally:
                browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
