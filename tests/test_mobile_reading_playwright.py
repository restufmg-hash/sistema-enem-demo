"""Run the real Chromium journeys locally, or against the published Demo with --base-url."""

import argparse
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from threading import Thread
from urllib.parse import urlencode, urljoin, urlsplit

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
PAGE_14 = "questao.html?ano=2024&dia=2&pagina=14&caderno=cdamarelo&cor=amarelo"
INDIVIDUAL = "questao.html?id=enem2024-d2-cdamarelo-q128"
QUESTION_ID = "enem:2024:regular_nacional:d2:q128"
DRAFT_KEY = "sistema_enem_rascunho_v1_" + QUESTION_ID
FIRST_KEY = "sistema_enem_primeira_" + QUESTION_ID
PRIVATE_FIELDS = {
    "answer_key", "correct_answer", "correct_option", "didactic_solution", "gabarito",
    "official_answer", "resolution", "solution",
}


class StaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@contextmanager
def demo_url(public_url):
    if public_url:
        yield public_url.rstrip("/") + "/"
        return
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(StaticHandler, directory=ROOT)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()


def open_page(page, url):
    assert page.goto(url).status == 200
    expect(page.locator("#page-questions")).to_have_attribute("aria-busy", "false")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def assert_images(page, count):
    images = page.locator("#page-questions img")
    expect(images).to_have_count(count)
    for image in images.all():
        image.evaluate("image => image.decode()")
        assert image.get_attribute("alt")


def assert_public_model(value):
    if isinstance(value, dict):
        assert not PRIVATE_FIELDS.intersection(key.lower() for key in value)
        for entry in value.values():
            assert_public_model(entry)
    elif isinstance(value, list):
        for entry in value:
            assert_public_model(entry)
    elif isinstance(value, str):
        assert not re.search(
            r"\b(?:gabarito|(?:resposta|alternativa)\s+correta)\s*[:=]\s*\(?[A-E]\b", value, re.I,
        )


def test_mobile(new_context, base, device, output):
    with new_context(**device) as context:
        page = context.new_page()
        assert page.goto(base).status == 200
        page.get_by_role("link", name=re.compile(r"^Questão 128\s")).click()
        page.get_by_role("link", name="Ler questões desta página").click()
        expect(page.locator("#page-questions")).to_have_attribute("aria-busy", "false")
        toggle = page.locator("#page-reading-mode")
        expect(toggle).to_have_text("Ver página inteira")
        expect(toggle).to_have_attribute("aria-pressed", "true")
        expect(page.locator(".page-columns")).to_have_css("grid-template-columns", re.compile(r"^\S+px$"))
        expect(page.locator(".page-description").first).to_have_css("font-size", "16px")
        expect(page.locator("#page-zoom-plus")).to_be_disabled()
        expect(page.locator("#form-resposta")).not_to_be_visible()
        first = page.locator(".page-question").first
        first.locator("summary").click()
        expect(first.locator("img")).to_be_visible()
        first.locator("summary").click()
        first.locator('input[value="B"]').check()
        page.reload()
        expect(first.locator('input[value="B"]')).to_be_checked()
        toggle.focus()
        toggle.press("Space")
        expect(toggle).to_have_text("Ler questões")
        expect(toggle).to_be_focused()
        expect(page.locator("#page-zoom-plus")).to_be_enabled()
        page.locator("#page-zoom-plus").click()
        expect(page.locator("#page-status")).to_have_text("Zoom da página: 120%")
        page.locator("#page-zoom-fit").click()
        expect(page.locator("#page-status")).to_have_text("Zoom da página: 100%")
        toggle.click()
        expect(first.locator('input[value="B"]')).to_be_checked()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if output:
            page.screenshot(path=output / "leitura-celular.png", animations="disabled")
        print("PASS celular 390 px: acesso pelo catálogo, texto 16 px, imagem expansível, teclado, zoom e rascunho após reload")


def test_desktop_and_resize(new_context, base, output):
    with new_context(viewport={"width": 1365, "height": 900}) as context:
        page = context.new_page()
        open_page(page, base + PAGE_14)
        toggle = page.locator("#page-reading-mode")
        expect(toggle).to_have_text("Ler questões")
        expect(page.locator(".page-columns")).to_have_css("grid-template-columns", re.compile(r"^\S+px \S+px$"))
        expect(page.locator(".page-question h3")).to_have_text([f"Questão {n}" for n in range(128, 133)])
        expect(page.locator("#page-questions input[type=radio]")).to_have_count(25)
        assert_images(page, 5)
        if output:
            page.screenshot(path=output / "pagina-desktop.png", animations="disabled")
        first = page.locator(".page-question").first
        id_ = "enem:2024:regular_nacional:d2:q128"
        draft_key = "sistema_enem_rascunho_v1_" + id_
        answer_key = "sistema_enem_primeira_" + id_
        page.evaluate(
            """([draft, answer]) => {
                localStorage.setItem(draft, JSON.stringify({ selected_option: 'C', confidence: 4 }));
                localStorage.setItem(answer, 'A');
            }""", [draft_key, answer_key],
        )
        page.reload()
        expect(first.locator('input[value="C"]')).to_be_checked()
        page.set_viewport_size({"width": 320, "height": 750})
        expect(toggle).to_have_text("Ver página inteira")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        first.locator('input[value="D"]').check()
        restored = page.evaluate(
            "([draft, answer]) => [JSON.parse(localStorage.getItem(draft)), localStorage.getItem(answer)]",
            [draft_key, answer_key],
        )
        assert restored == [{"selected_option": "D", "confidence": 4}, "A"]
        page.set_viewport_size({"width": 1365, "height": 900})
        expect(toggle).to_have_text("Ler questões")
        expect(first.locator('input[value="D"]')).to_be_checked()
        toggle.click()
        page.set_viewport_size({"width": 320, "height": 750})
        page.set_viewport_size({"width": 1365, "height": 900})
        expect(toggle).to_have_text("Ver página inteira")
        expect(first.locator('input[value="D"]')).to_be_checked()
        print("PASS desktop 1365 px e reflow a 320 px: vista em duas colunas, 5 imagens, 25 alternativas e seleção/manual preservadas")


def test_published_content(new_context, base):
    with new_context(viewport={"width": 390, "height": 844}) as context:
        page = context.new_page()
        cases = [
            ("id=enem2024-d2-cdamarelo-q124&pagina=13", range(124, 128), 4),
            ("ano=2024&dia=2&pagina=15&caderno=cdamarelo", [133], 1),
            ("id=enem2024-d2-cdamarelo-q102&pagina=5", [101, 102, 103], 3),
            ("ano=2025&dia=1&pagina=2&idioma=en", [1, 2, 3], 3),
            ("ano=2025&dia=1&pagina=4&idioma=es", [1, 2, 3], 3),
            ("ano=2025&dia=1&pagina=7&idioma=pt", range(6, 11), 10),
        ]
        for query, numbers, images in cases:
            open_page(page, base + "questao.html?" + query)
            expect(page.locator(".page-question h3")).to_have_text([
                re.compile(rf"^Questão {number}(?:Anulada pelo INEP)?$") for number in numbers
            ])
            if "q102" in query:
                expect(page.get_by_text("Anulada pelo INEP", exact=True)).to_be_visible()
            if "idioma=" in query:
                expect(page.locator(".page-description").first).to_have_attribute("lang", query[-2:])
                # Foreign-language stimuli retain their language; A-E are Portuguese.
                option_languages = page.locator(".option > span > span:last-child").evaluate_all(
                    "nodes => nodes.map(node => node.closest('[lang]').lang)"
                )
                assert option_languages == ["pt-BR"] * (5 * len(numbers)), option_languages
            expect(page.locator("#page-questions input[type=radio]")).to_have_count(5 * len(numbers))
            page.locator("#page-reading-mode").click()
            assert_images(page, images)
        assert page.goto(base + "questao.html?pagina=999&ano=2024").status == 200
        expect(page.get_by_text(re.compile(r"Página não encontrada"))).to_be_visible()
        assert page.goto(base + "enem2024-q122.html").status == 200
        page.wait_for_url(base + "questao.html?id=enem2024-d2-cdamarelo-q122")
        expect(page.locator("#form-resposta")).to_be_visible()
        page.locator('#form-resposta input[value="A"]').check()
        page.get_by_role("button", name="Registrar minha resposta").click()
        expect(page.locator("#resultado")).to_contain_text("apenas neste navegador")
        print("PASS conteúdo público: p13, p15 disponível, anulada, idiomas, texto-base, link antigo e resposta individual local")


def register(page, touch=False):
    button = page.get_by_role("button", name="Registrar minha resposta")
    button.evaluate("button => button.scrollIntoView({ block: 'center' })")
    (button.tap if touch else button.click)(timeout=6000)


def test_individual_recovery(new_context, base, settings, label):
    with new_context(**settings) as context:
        # A configuração antiga, mesmo preenchida, já não governa o fluxo público.
        context.add_init_script("window.SISTEMA_ENEM_API = location.origin + '/teste-sem-post';")
        page = context.new_page()
        assert page.goto(base).status == 200
        destino = page.get_by_role("link", name="acesse o Sistema ENEM").get_attribute("href")
        assert page.goto(base + INDIVIDUAL).status == 200
        expect(page.get_by_role("link", name="acesse o Sistema ENEM")).to_have_attribute("href", destino)
        expect(page.locator("#form-resposta")).to_be_visible()
        page.locator("#enunciado").evaluate("image => image.decode()")
        assert not page.locator('script[src="config.js"]').count()
        b = page.locator('#alternativas input[value="B"]')
        c = page.locator('#alternativas input[value="C"]')
        status = page.locator("#resultado")
        b.check()
        expect(status).to_contain_text("guardada como rascunho")
        assert page.evaluate("key => localStorage.getItem(key)", FIRST_KEY) is None
        page.reload()
        expect(b).to_be_checked()
        expect(status).to_contain_text("Rascunho recuperado")
        page.locator("#enunciado").evaluate("image => image.decode()")
        register(page, settings.get("has_touch", False))
        expect(status).to_contain_text("alternativa B")
        page.reload()
        expect(b).to_be_checked()
        expect(status).to_contain_text("alternativa B")

        page.get_by_role("link", name="Ler questões desta página").click()
        first = page.locator(".page-question").first
        expect(first.locator('input[value="B"]')).to_be_checked()
        first.locator('input[value="C"]').check()
        expect(first.get_by_role("status")).to_have_text("Rascunho guardado neste navegador.")
        toggle = page.locator("#page-reading-mode")
        toggle.click()
        toggle.click()
        expect(first.locator('input[value="C"]')).to_be_checked()
        first.get_by_role("link", name="Abrir questão 128").click()
        expect(c).to_be_checked()
        expect(status).to_contain_text("A seleção atual é diferente")
        page.locator("#enunciado").evaluate("image => image.decode()")
        register(page, settings.get("has_touch", False))
        expect(status).to_contain_text("alternativa B")
        assert page.evaluate("key => localStorage.getItem(key)", FIRST_KEY) == "B"
        assert page.evaluate("key => JSON.parse(localStorage.getItem(key)).selected_option", DRAFT_KEY) == "C"
        assert page.evaluate("Object.keys(sessionStorage).length") == 0
        print(f"PASS individual {label}: rascunho e primeira resposta recuperados, leitura e retorno preservados, link do Sistema mantido")


def test_storage_failure(new_context, base):
    cases = {
        "escrita recusada": "Storage.prototype.setItem = () => { throw new DOMException('teste', 'QuotaExceededError'); };",
        "escrita descartada": "Storage.prototype.setItem = () => {};",
        "acesso bloqueado": "Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('teste', 'SecurityError'); } });",
    }
    for label, script in cases.items():
        with new_context() as context:
            context.add_init_script(script)
            page = context.new_page()
            assert page.goto(base + INDIVIDUAL).status == 200
            radio = page.locator('#alternativas input[value="A"]')
            radio.check()
            status = page.locator("#resultado")
            expect(status).to_contain_text("Não foi possível guardar o rascunho")
            register(page)
            expect(status).to_have_text("Não foi possível registrar a resposta neste navegador.")
            page.reload()
            expect(radio).not_to_be_checked()
            expect(status).not_to_be_visible()
            page.get_by_role("link", name="Ler questões desta página").click()
            first = page.locator(".page-question").first
            first.locator('input[value="B"]').check()
            expect(first.get_by_role("status")).to_contain_text("Não foi possível guardar o rascunho")
            print(f"PASS armazenamento {label}: individual e leitura informam falha, sem falsa confirmação")


def test_http_error_responses(new_context, base):
    catalog = json.loads((ROOT / "catalogo.json").read_text(encoding="utf-8"))
    item = next(row for row in catalog["items"] if row["question_id"] == QUESTION_ID)
    for status in (404, 503):
        for target in ("index", "question_catalog", "question_data", "reading_data"):
            with new_context(viewport={"width": 390, "height": 844}) as context:
                resource = "catalogo.json" if target in ("index", "question_catalog") else item["data"]
                # A parseable error body must never be mistaken for a successful fetch.
                payload = (ROOT / resource).read_text(encoding="utf-8")
                context.route("**/" + resource, lambda route: route.fulfill(
                    status=status, content_type="application/json", body=payload
                ))
                page = context.new_page()
                url = base if target == "index" else base + (
                    PAGE_14 if target == "reading_data" else INDIVIDUAL
                )
                assert page.goto(url).status == 200
                if target == "index":
                    expect(page.locator("#erro")).to_contain_text("Não foi possível carregar o catálogo público")
                    expect(page.locator("#catalogo a")).to_have_count(0)
                elif target == "reading_data":
                    first = page.locator(".page-question").first
                    expect(first).to_contain_text("Não foi possível carregar o texto e as alternativas.")
                    expect(first.locator("input[type=radio]")).to_have_count(0)
                else:
                    message = "Não foi possível carregar " + (
                        "o catálogo público." if target == "question_catalog" else "as alternativas."
                    )
                    expect(page.locator("#meta")).to_have_text(message)
                    expect(page.locator("#form-resposta")).not_to_be_visible()
                assert page.evaluate("Object.keys(localStorage).length") == 0
                print(f"PASS HTTP {status} {target}: valid JSON error body rejected, no response registered")


def test_required_question_images(new_context, base):
    catalog = json.loads((ROOT / "catalogo.json").read_text(encoding="utf-8"))
    individual = next(row for row in catalog["items"] if row["question_id"] == QUESTION_ID)
    shared = next(row for row in catalog["items"] if row.get("imagem_texto"))
    for viewport in ({"width": 1365, "height": 900}, {"width": 390, "height": 844}):
        for scenario in ("pending", "missing", "corrupt", "shared_unavailable"):
            item = shared if scenario == "shared_unavailable" else individual
            resource = item["imagem_texto"] if scenario == "shared_unavailable" else item["imagem"]
            first_key = "sistema_enem_primeira_" + item["question_id"]
            draft_key = "sistema_enem_rascunho_v1_" + item["question_id"]
            with new_context(viewport=viewport) as context:
                origin = urlsplit(base).scheme + "://" + urlsplit(base).netloc
                context.add_init_script("if (location.origin === " + json.dumps(origin) + ") {"
                                        "localStorage.setItem(" + json.dumps(first_key) + ", 'B');"
                                        "localStorage.setItem(" + json.dumps(draft_key) + ", '{\"selected_option\":\"C\"}'); }")
                pending = []
                if scenario == "pending":
                    context.route("**/" + resource, lambda route: pending.append(route))
                else:
                    status = {"missing": 404, "corrupt": 200, "shared_unavailable": 503}[scenario]
                    body = b"invalid PNG" if scenario == "corrupt" else b""
                    context.route("**/" + resource, lambda route: route.fulfill(
                        status=status, content_type="image/png", body=body))
                page = context.new_page()
                with page.expect_response("**/" + item["data"]) as data_response:
                    assert page.goto(base + "questao.html?id=" + item["id"],
                                     wait_until="domcontentloaded").status == 200
                data_response.value.body()
                page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                expect(page.locator("#form-resposta")).not_to_be_visible(timeout=2000)
                expect(page.locator("#alternativas input")).to_have_count(0)
                if scenario == "pending":
                    assert len(pending) == 1
                    pending[0].fulfill(status=200, content_type="image/png", body=(ROOT / resource).read_bytes())
                else:
                    expect(page.locator("#meta")).to_have_text("Não foi possível carregar as imagens da questão.")
                    context.unroute("**/" + resource)
                    page.reload()
                expect(page.locator("#form-resposta")).to_be_visible()
                expect(page.locator('#alternativas input[value="C"]')).to_be_checked()
                expect(page.locator("#resultado")).to_contain_text("alternativa B")
                assert page.evaluate("key => localStorage.getItem(key)", first_key) == "B"
                assert page.evaluate("key => JSON.parse(localStorage.getItem(key)).selected_option", draft_key) == "C"
                print(f"PASS imagem obrigatória {scenario} {viewport['width']} px: aguarda/recusa mídia, recupera sem alterar respostas")


def test_question_payload_contract(new_context, base):
    catalog = json.loads((ROOT / "catalogo.json").read_text(encoding="utf-8"))
    item = next(row for row in catalog["items"] if row["question_id"] == QUESTION_ID)
    model = json.loads((ROOT / item["data"]).read_text(encoding="utf-8"))
    variants = {
        "wrong_identity": {**model, "question_id": "enem:2099:synthetic:d1:q001"},
        "missing_identity": {key: value for key, value in model.items() if key != "question_id"},
        "null_model": None,
        "invalid_options": {**model, "options": {}},
        "missing_option": {**model, "options": model["options"][:-1]},
        "duplicate_option": {**model, "options": model["options"][:-1] + [model["options"][0]]},
        "invalid_blocks": {**model, "blocks": {}},
        "null_block": {**model, "blocks": [None]},
        "numeric_block_text": {**model, "blocks": [{"text": 123}]},
        "object_block_text": {**model, "blocks": [{"text": {"invalid": True}}]},
    }
    # A structurally valid payload must still fail closed on private fields,
    # including nested metadata and fields whose value is null.
    for field in sorted(PRIVATE_FIELDS):
        variants[field + "_root"] = {**model, field: None}
        for location in ("blocks", "options"):
            variants[field + "_" + location] = {
                **model, location: [
                    {**model[location][0], "metadata": [{"nested": {field: None}}]},
                    *model[location][1:],
                ],
            }
    for name, text in (("null", None), ("numeric", 123),
                       ("object", {"invalid": True}), ("blank", "   ")):
        variants[name + "_option_text"] = {
            **model, "options": [{**model["options"][0], "text": text}, *model["options"][1:]]
        }
    for name, model_variant in variants.items():
        for reading in (False, True):
            with new_context(viewport={"width": 390, "height": 844}) as context:
                payload = json.dumps(model_variant)
                context.route("**/" + item["data"], lambda route: route.fulfill(
                    status=200, content_type="application/json", body=payload
                ))
                page = context.new_page()
                assert page.goto(base + (PAGE_14 if reading else INDIVIDUAL)).status == 200
                if reading:
                    first = page.locator(".page-question").first
                    expect(first).to_contain_text("Não foi possível carregar o texto e as alternativas.")
                    expect(first.locator("input[type=radio]")).to_have_count(0)
                else:
                    expect(page.locator("#meta")).to_have_text("Não foi possível carregar as alternativas.")
                    expect(page.locator("#form-resposta")).not_to_be_visible()
                    expect(page.locator("#alternativas input")).to_have_count(0)
                assert page.evaluate("Object.keys(localStorage).length") == 0
                print(f"PASS payload {name} reading={reading}: incompatible model rejected without local answer")


def test_catalog_metadata_is_text(new_context, base):
    original = json.loads((ROOT / "catalogo.json").read_text(encoding="utf-8"))
    marker = '<svg onload="window.__catalogMetadataExecuted = true"></svg>'
    for qid in (QUESTION_ID, "enem:2024:regular_nacional:d2:q102"):
        for field in ("prova", "area", "numero_oficial", "pagina"):
            catalog = json.loads(json.dumps(original))
            item = next(row for row in catalog["items"] if row["question_id"] == qid)
            item[field] = marker
            with new_context(viewport={"width": 390, "height": 844}) as context:
                context.route("**/catalogo.json", lambda route: route.fulfill(
                    status=200, content_type="application/json", body=json.dumps(catalog)
                ))
                page = context.new_page()
                assert page.goto(base + "questao.html?id=" + item["id"]).status == 200
                expect(page.locator("#form-resposta")).to_be_visible()
                meta = page.locator("#meta")
                assert page.evaluate("window.__catalogMetadataExecuted === undefined"), field
                expect(meta.locator("svg")).to_have_count(0)
                expect(meta).to_contain_text(marker)
                expect(meta.locator("strong")).to_have_count(1)
                expect(meta.locator(".badge")).to_have_count(1 if item.get("anulada") else 0)
                expect(page.locator("#alternativas input")).to_have_count(5)
                assert page.evaluate("Object.keys(localStorage).length") == 0
                print(f"PASS metadata as text:{field},annulled={bool(item.get('anulada'))};no script or local answer")


def test_catalog_payload_contract(new_context, base):
    catalog = json.loads((ROOT / "catalogo.json").read_text(encoding="utf-8"))
    item = catalog["items"][0]
    other = catalog["items"][1]
    assert other["question_id"] != item["question_id"]
    invalid = {
        "duplicate_id": {"items": [item, {**other, "id": item["id"]}]},
        "duplicate_question_id": {"items": [item, {**other, "question_id": item["question_id"]}]},
        "cross_identity_collision": {"items": [item, {**other, "id": item["question_id"]}]},
        "null_catalog": None,
        "missing_items": {},
        "items_object": {"items": {}},
        "null_item": {"items": [None]},
        "missing_question_id": {"items": [{key: value for key, value in item.items() if key != "question_id"}]},
        "missing_data_source": {"items": [{key: value for key, value in item.items() if key != "data"}]},
        "mixed_valid_and_invalid": {"items": [item, None]},
        "aliases_string": {"items": [{**item, "aliases": "synthetic-legacy-alias"}]},
        "aliases_object": {"items": [{**item, "aliases": {}}]},
        "aliases_null_entry": {"items": [{**item, "aliases": [None]}]},
        "aliases_number_entry": {"items": [{**item, "aliases": [123]}]},
        "aliases_empty_entry": {"items": [{**item, "aliases": [""]}]},
        "aliases_blank_entry": {"items": [{**item, "aliases": [" "]}]},
    }
    for name, payload in invalid.items():
        for target in ("index", "individual", "reading"):
            with new_context(viewport={"width": 390, "height": 844}) as context:
                context.route("**/catalogo.json", lambda route: route.fulfill(
                    status=200, content_type="application/json", body=json.dumps(payload)
                ))
                page = context.new_page()
                url = base if target == "index" else base + (PAGE_14 if target == "reading" else INDIVIDUAL)
                assert page.goto(url).status == 200
                if target == "index":
                    expect(page.locator("#erro")).to_contain_text("Não foi possível carregar o catálogo público")
                    expect(page.locator("#catalogo a")).to_have_count(0)
                else:
                    expect(page.locator("#meta")).to_have_text("Não foi possível carregar o catálogo público.")
                    expect(page.locator("#form-resposta")).not_to_be_visible()
                    expect(page.locator("#page-shell")).not_to_be_visible()
                assert page.evaluate("Object.keys(localStorage).length") == 0
                print(f"PASS catalogue contract:{name},{target};clear error,no partial catalogue or answer")

    # One row may use its canonical ID in both fields without ambiguity.
    canonical = {**item, "id": item["question_id"]}
    with new_context(viewport={"width": 390, "height": 844}) as context:
        context.route("**/catalogo.json", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps({"items": [canonical]})
        ))
        page = context.new_page()
        assert page.goto(base).status == 200
        links = page.locator("#catalogo a")
        expect(links).to_have_count(1)
        links.first.click()
        expect(page.locator("#form-resposta")).to_be_visible()
        expect(page.locator("#alternativas input")).to_have_count(5)
        page.get_by_role("link", name="Ler questões desta página").click()
        expect(page.locator(".page-question")).to_have_count(1)
        expect(page.locator("#page-questions input[type=radio]")).to_have_count(5)
        assert page.evaluate("Object.keys(localStorage).length") == 0
        print("PASS catalogue canonical identity: same-row ID preserved across index, individual and reading")


def test_explicit_identity_scope(new_context, base):
    catalog = json.loads((ROOT / "catalogo.json").read_text(encoding="utf-8"))
    rows = [dict(row) for row in catalog["items"][:3]]
    shared, unique = "synthetic-shared-alias", "synthetic-unique-alias"
    rows[0]["aliases"] = [shared, unique]
    rows[1]["aliases"] = [shared]
    rows[2]["aliases"] = []

    def occurrence(row):
        source = row["occurrence"]
        return {name: source[key] for name, key in
                [("ano", "ano"), ("dia", "dia"), ("caderno", "caderno"),
                 ("cor", "cor"), ("numero", "numero_oficial")]
                if source.get(key) is not None}

    def open_query(query):
        context = new_context(viewport={"width": 390, "height": 844})
        context.route("**/catalogo.json", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps({"items": rows})
        ))
        models = []
        context.on("request", lambda request: models.append(request.url)
                   if urlsplit(request.url).path.endswith(".json") and
                   not urlsplit(request.url).path.endswith("/catalogo.json") else None)
        page = context.new_page()
        assert page.goto(base + "questao.html?" + urlencode(query)).status == 200
        return context, page, models

    for query in [{"id": "synthetic-unknown-id"},
                  {"id": "synthetic-unknown-id", **occurrence(rows[2])},
                  {"id": shared, **occurrence(rows[2])}]:
        context, page, models = open_query(query)
        try:
            expect(page.locator("#meta")).to_have_text("Questão não encontrada no catálogo público.")
            expect(page.locator("#form-resposta")).not_to_be_visible()
            assert models == []
            assert page.evaluate("Object.keys(localStorage).length") == 0
        finally:
            context.close()

    for query, expected in [({"id": rows[0]["id"]}, rows[0]),
                            ({"id": rows[0]["question_id"]}, rows[0]),
                            ({"id": unique}, rows[0]),
                            ({"id": shared, **occurrence(rows[1])}, rows[1]),
                            (occurrence(rows[2]), rows[2])]:
        context, page, models = open_query(query)
        try:
            expect(page.locator("#form-resposta")).to_be_visible()
            expect(page.locator("#alternativas input")).to_have_count(5)
            assert models == [urljoin(base, expected["data"])]
            assert page.evaluate("Object.keys(localStorage).length") == 0
        finally:
            context.close()

    context, page, models = open_query({"id": shared})
    try:
        expect(page.locator("#meta li a")).to_have_count(2)
        expect(page.locator("#form-resposta")).not_to_be_visible()
        assert models == []
    finally:
        context.close()
    print("PASS explicit identity: unknown IDs rejected; aliases stay within their candidates; occurrence-only links preserved")

    canonical_variants = [{key: value for key, value in rows[0].items() if key != "aliases"},
                          {**rows[0], "aliases": None}, {**rows[0], "aliases": []}]
    for canonical in canonical_variants:
        with new_context(viewport={"width": 390, "height": 844}) as context:
            context.route("**/catalogo.json", lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps({"items": [canonical]})
            ))
            page = context.new_page()
            assert page.goto(base + "questao.html?" + urlencode({"id": canonical["id"]})).status == 200
            expect(page.locator("#form-resposta")).to_be_visible()
            expect(page.locator("#alternativas input")).to_have_count(5)
            assert page.evaluate("Object.keys(localStorage).length") == 0
    print("PASS alias compatibility: absent/null/empty preserve canonical lookup; valid aliases already covered")


def test_numeric_selector_contract(new_context, base):
    catalog = json.loads((ROOT / "catalogo.json").read_text(encoding="utf-8"))
    item = next(row for row in catalog["items"] if row["question_id"] == QUESTION_ID)
    source = item["occurrence"]
    occurrence = {"ano": source["ano"], "dia": source["dia"],
                  "caderno": source["caderno"], "cor": source["cor"],
                  "numero": source["numero_oficial"]}
    invalid = [
        {**occurrence, "ano": "NaN"}, {**occurrence, "dia": "0"},
        {**occurrence, "numero": "Infinity"}, {**occurrence, "numero": "1.5"},
        {**occurrence, "n": "wrong"}, {**occurrence, "numero": "0x80"},
        {**occurrence, "numero": "9007199254740992"},
        {"pagina": "oops", **occurrence},
    ]
    for query in invalid:
        with new_context(viewport={"width": 390, "height": 844}) as context:
            models = []
            context.on("request", lambda request: models.append(request.url)
                       if "/data/" in urlsplit(request.url).path else None)
            page = context.new_page()
            assert page.goto(base + "questao.html?" + urlencode(query)).status == 200
            expect(page.locator("#meta")).to_contain_text("Parâmetro numérico inválido")
            expect(page.locator("#form-resposta")).not_to_be_visible()
            expect(page.locator("#page-shell")).not_to_be_visible()
            assert models == []
            assert page.evaluate("Object.keys(localStorage).length") == 0
    valid = [{**occurrence, "numero": "00128"}, {**occurrence, "ano": ""},
             {**occurrence, "numero": " ", "n": "00128"},
             {**{key: value for key, value in occurrence.items() if key != "numero"}, "n": "00128"}]
    for query in valid:
        with new_context(viewport={"width": 390, "height": 844}) as context:
            page = context.new_page()
            assert page.goto(base + "questao.html?" + urlencode(query)).status == 200
            expect(page.locator("#form-resposta")).to_be_visible()
            expect(page.locator("#alternativas input")).to_have_count(5)
            assert page.evaluate("Object.keys(localStorage).length") == 0
    print("PASS numeric selectors: malformed/zero/fraction/unsafe values rejected; leading zeros, optional blanks and n alias preserved")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)

    catalog = json.loads((ROOT / "catalogo.json").read_text(encoding="utf-8"))
    assert_public_model(catalog)
    for row in catalog["items"]:
        assert_public_model(json.loads((ROOT / row["data"]).read_text(encoding="utf-8")))

    with demo_url(args.base_url) as base, sync_playwright() as playwright:
        expected_host = urlsplit(base).netloc
        requests, errors = [], []
        # Observe every page created for the journeys, including production readback.
        browser = playwright.chromium.launch(headless=True)
        def checked_context(**settings):
            context = browser.new_context(**settings)
            context.on("request", lambda request: requests.append((request.method, urlsplit(request.url).netloc)))
            context.on("page", lambda page: page.on("pageerror", lambda error: errors.append(str(error))))
            context.route("**/*", lambda route: route.continue_()
                          if route.request.method == "GET" and urlsplit(route.request.url).netloc == expected_host
                          else route.abort())
            return context

        try:
            test_mobile(checked_context, base, playwright.devices["iPhone 13"], args.screenshots)
            test_desktop_and_resize(checked_context, base, args.screenshots)
            test_published_content(checked_context, base)
            test_http_error_responses(checked_context, base)
            test_required_question_images(checked_context, base)
            test_question_payload_contract(checked_context, base)
            test_catalog_metadata_is_text(checked_context, base)
            test_catalog_payload_contract(checked_context, base)
            test_explicit_identity_scope(checked_context, base)
            test_numeric_selector_contract(checked_context, base)
            test_individual_recovery(checked_context, base, {"viewport": {"width": 1365, "height": 900}}, "desktop 1365 px")
            test_individual_recovery(checked_context, base, playwright.devices["iPhone 13"], "celular 390 px")
            test_storage_failure(checked_context, base)
        finally:
            browser.close()
        assert requests and set(requests) == {("GET", expected_host)}, requests
        assert not errors, errors
        print(f"PASS privacidade e regressão: {len(catalog['items'])} modelos públicos, 0 POST, 0 origens externas e 0 erros JS")


if __name__ == "__main__":
    main()
