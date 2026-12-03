import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { resolve, dirname } from "node:path";
import vm from "node:vm";

const base = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const html = readFileSync(resolve(base, "questao.html"), "utf8");
const code = html.match(/<script>\s*([\s\S]*?)<\/script>/)?.[1];
assert.ok(code, "script embutido da página deve existir");
// Bytes sinteticos constantes exclusivamente para o mock de integridade.
const FAKE_IMAGE_BYTES = Buffer.from("PNG-publico-sintetico-para-QA-reprodutivel");
const FAKE_IMAGE_SHA = createHash("sha256").update(FAKE_IMAGE_BYTES).digest("hex").toUpperCase();

function createHarness(responses, options = {}) {
  const questionId = "enem:2024:regular_nacional:d2:q133";
  const key = "sistema_enem_attempt_" + questionId;
  const localData = options.localData ?? new Map();
  const sessionData = options.sessionData ?? new Map();
  const elements = new Map();
  const posts = [];
  const localLockCalls = [];
  const pagehideListeners = [];
  const storageListeners = [];
  const revokedImageBlobs = [];
  let blobSequence = 0;
  const validImageBytes = FAKE_IMAGE_BYTES;
  const imageSha = FAKE_IMAGE_SHA;
  let uuid = 0;

  function element() {
    return {
      hidden: false, className: "", textContent: "", innerHTML: "",
      disabled: false, style: {}, children: [],
      async decode() {
        if (options.imageDecodeHangFor === this.id) {
          await new Promise(() => {});
        }
        if (options.imageDecodeFailureFor === this.id) {
          throw new Error("Imagem indisponivel no teste");
        }
      },
      appendChild(node) { this.children.push(node); },
      querySelector(selector) {
        return this.children.find((node) => node?.name &&
          selector.includes('name="' + node.name + '"')) ?? null;
      },
      setAttribute() {},
      addEventListener(type, fn) { this["on_" + type] = fn; },
    };
  }
  const getElement = (id) => {
    if (!elements.has(id)) {
      const node = element();
      node.id = id;
      // Reproduzir o atributo HTML hidden presente antes do bootstrap.
      if (["figura", "figura_texto", "form-resposta"].includes(id)) node.hidden = true;
      elements.set(id, node);
    }
    return elements.get(id);
  };
  const option = { value: "A" };
  const confidence = { value: "3" };
  const button = element();
  const document = {
    title: "",
    getElementById: getElement,
    createElement: element,
    createTextNode: (v) => ({ textContent: v }),
    querySelector: (selector) => {
      if (selector === 'input[name="alternativa"]:checked') return option;
      if (selector === 'input[name="confianca"]:checked') return confidence;
      if (selector === '#form-resposta button[type="submit"]') return button;
      return null;
    },
  };
  const store = (map) => ({
    getItem(k) { return map.has(k) ? map.get(k) : null; },
    setItem(k, v) { map.set(k, String(v)); },
    removeItem(k) {
      if (map === sessionData && options.removeFailureFor === k) {
        throw new Error("Falha simulada na remoção local");
      }
      map.delete(k);
    },
  });
  const defaultItem = {
    id: "q133", question_id: questionId, numero_oficial: 133,
    ano: 2024, prova: "ENEM", pagina: 15, area: "CN",
    fonte: "INEP", imagem: "assets/q133.png", data: "data/q133.json",
    sha256_imagem: imageSha,
    ...(options.withTextBase ? { imagem_texto: "assets/texto-ficticio.png",
      sha256_imagem_texto: imageSha } : {}),
    ...options.catalogItemOverrides,
    occurrence: {
      ano: 2024, dia: 2, caderno: "cdamarelo",
      cor: "amarelo", idioma: null, numero_oficial: 133,
    },
  };
  const fetch = async (url, init) => {
    if (url === "catalogo.json") return {
      ok: (options.catalogHttpStatus ?? 200) >= 200 && (options.catalogHttpStatus ?? 200) < 300,
      status: options.catalogHttpStatus ?? 200,
      json: async () => Object.prototype.hasOwnProperty.call(options, "catalogResponse")
        ? options.catalogResponse : ({ items: options.catalog ?? [defaultItem] }),
    };
    if (url === "assets/q133.png" || url === "assets/texto-ficticio.png") {
      const value = options.assetBytesOverride?.[url] ?? validImageBytes;
      const bytes = Buffer.from(value);
      return {
        ok: true, status: 200,
        arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset,
          bytes.byteOffset + bytes.byteLength),
      };
    }
    if (url === "data/q133.json") return {
      ok: (options.dataHttpStatus ?? 200) >= 200 && (options.dataHttpStatus ?? 200) < 300,
      status: options.dataHttpStatus ?? 200,
      json: async () => options.questionData ?? ({
        question_id: questionId,
        options: [..."ABCDE"].map((label) => ({ label, text: "Opção de teste " + label })),
      }),
    };
    posts.push(JSON.parse(init.body));
    if (!responses.length) throw new Error("Sem resposta simulada");
    const next = responses.shift();
    if (next instanceof Error) throw next;
    if (next?.waitForAbort) {
      return new Promise((_, reject) => {
        assert.ok(init.signal, "POST deve ter sinal de cancelamento");
        init.signal.addEventListener("abort", () =>
          reject(Object.assign(new Error("Abortado"), { name: "AbortError" })));
      });
    }
    if (typeof next === "function") return next();
    return {
      ok: next.ok ?? true,
      status: next.status ?? 200,
      json: async () => {
        if (next.invalidJson) throw new SyntaxError("Resposta inválida");
        // O contrato real (v12-v14) sempre vincula a resposta ao envio.
        // rawBody preserva corpos deliberadamente malformados nos testes negativos.
        if (next.body?.persisted === true && !next.rawBody) {
          const last = posts[posts.length - 1];
          return {
            question_id: last.question_id,
            client_attempt_id: last.client_attempt_id,
            attempt_receipt: "123e4567-e89b-12d3-a456-426614174000",
            ...next.body,
          };
        }
        return next.body;
      },
    };
  };

  const window = {
    SISTEMA_ENEM_API: options.apiDisabled ? "" : "https://example.invalid/exec",
    addEventListener(name, listener) {
      if (name === "pagehide") pagehideListeners.push(listener);
      if (name === "storage") storageListeners.push(listener);
    },
  };
  vm.runInNewContext(code.replace(/iniciar\(\);\s*$/, "iniciar().catch((err) => { window.__bootstrapError = String(err); });"), {
    window,
    navigator: options.noWebLocks ? {} : { locks: options.lockManager ?? {
      async request(name, opts, callback) {
        localLockCalls.push({ name, mode: opts.mode });
        return callback({name, mode: opts.mode});
      },
    } },
    document, location: { search: options.search ?? "?id=q133" }, URLSearchParams,
    fetch,
    sessionStorage: options.noSessionStorage
      ? { getItem() { throw new Error("Indisponível"); },
          setItem() { throw new Error("Indisponível"); },
          removeItem() { throw new Error("Indisponível"); } }
      : store(sessionData),
    localStorage: options.noLocalStorage
      ? { getItem() { throw new Error("Indisponível"); },
          setItem() { throw new Error("Indisponível"); },
          removeItem() { throw new Error("Indisponível"); } }
      : store(localData),
    crypto: {
      randomUUID: () => "nonce-" + String(++uuid).padStart(4, "0"),
      ...(!options.noWebCrypto ? {
        subtle: {
          digest: async (_alg, bytes) => {
            const hash = createHash("sha256").update(Buffer.from(bytes)).digest();
            return hash.buffer.slice(hash.byteOffset, hash.byteOffset + hash.byteLength);
          },
        },
      } : {}),
    },
    URL: {
      createObjectURL: () => "blob:simulated-image-qa-" + (++blobSequence),
      revokeObjectURL(url) { revokedImageBlobs.push(url); },
    },
    Blob,
    ...(options.noAbortController ? {} : { AbortController }),
    // Expor temporizadores reais ao VM e comprimir apenas o prazo de imagem
    // nos testes de timeout. Testes de POST mantem timeout falso original.
    setTimeout: (cb, ms) => setTimeout(cb,
      ms === 15000 && options.testImageTimeoutDelayMs != null
        ? options.testImageTimeoutDelayMs : options.testAbortDelayMs ?? ms),
    clearTimeout,
    Date, Math, Number, String,
  }, { filename: "questao.html" });

  async function bootstrap() {
    await new Promise((resolveTick) => setImmediate(resolveTick));
    assert.equal(window.__bootstrapError, undefined, "Falha na inicializacao");
  }
  async function ready() {
    // Escoa as microtarefas do contexto vm em uma volta real do event loop.
    await bootstrap();
    assert.equal(typeof getElement("form-resposta").on_submit, "function",
      JSON.stringify({ bootstrapError: window.__bootstrapError, meta: getElement("meta").textContent }));
  }
  async function submit() {
    await ready();
    return getElement("form-resposta").on_submit({ preventDefault() {} });
  }
  return {
    key, posts, localData, sessionData, button, option, confidence, submit, ready, bootstrap,
    revokedImageBlobs, localLockCalls,
    dispatchPagehide(persisted) {
      for (const handler of pagehideListeners) handler({ persisted });
    },
    dispatchStorage(key, newValue) {
      for (const handler of storageListeners) handler({ key, newValue });
    },
    formInputs: () => [
      ...getElement("alternativas").children.map((label) => label.children[0]),
      ...getElement("confianca").children.map((label) => label.children[0]),
    ],
    meta: () => getElement("meta").textContent,
    formHidden: () => getElement("form-resposta").hidden,
    selectedControls: () => ({
      alternativas: getElement("alternativas").children
        .map((label) => label.children[0])
        .filter((node) => node?.checked).map((node) => node.value),
      confianca: getElement("confianca").children
        .map((label) => label.children[0])
        .filter((node) => node?.checked).map((node) => node.value),
    }),
    result: () => getElement("resultado"),
  };
}

test("HTTP 200 com erro not_found nao confirma e retém nonce para replay", async () => {
  const h = createHarness([
    { body: { error: "not_found" } },
    { body: { persisted: true, correct: true, official_status: "valid" } },
  ]);
  await h.submit();
  assert.equal(h.posts.length, 1);
  assert.equal(h.result().className, "erro");
  assert.equal(h.sessionData.has(h.key), true);
  const nonce = h.posts[0].client_attempt_id;
  await h.submit();
  assert.equal(h.posts[1].client_attempt_id, nonce);
  assert.equal(h.result().className, "ok");
  assert.match(h.result().textContent, /Correta!/);
  assert.equal(h.sessionData.has(h.key), false);
});

test("JSON malformado conserva identificador e nao exibe feedback", async () => {
  const h = createHarness([{ invalidJson: true },
    { body: { persisted: true, correct: false, official_status: "valid" } }]);
  await h.submit();
  assert.equal(h.result().className, "erro");
  assert.equal(h.sessionData.has(h.key), true);
  await h.submit();
  assert.equal(h.posts[0].client_attempt_id, h.posts[1].client_attempt_id);
  assert.match(h.result().textContent, /Incorreta/);
  assert.equal(h.sessionData.has(h.key), false);
});

test("falha na limpeza após recibo nunca deixa nonce solto para novo POST", async () => {
  const receipt = { body: { persisted: true, correct: false, official_status: "valid" } };

  // Se o nonce não puder ser removido, ambos os valores permanecem;
  // sem segundo POST na página, mas replay na recarga conserva a identidade.
  const key = "sistema_enem_attempt_enem:2024:regular_nacional:d2:q133";
  const blockedNonce = createHarness([receipt, receipt], {
    removeFailureFor: key,
  });
  await blockedNonce.submit();
  assert.equal(blockedNonce.result().className, "ok");
  assert.equal(blockedNonce.sessionData.has(key), true);
  assert.equal(blockedNonce.sessionData.has(key + "_payload"), true);
  await blockedNonce.submit();
  assert.equal(blockedNonce.posts.length, 1);
  assert.equal(blockedNonce.button.disabled, true);
  assert.equal(blockedNonce.result().className, "ok");

  // Se somente o payload não puder ser removido, o nonce já foi apagado.
  // O payload órfão bloqueia novo UUID, em vez de duplicar uma gravação.
  const blockedPayload = createHarness([receipt], {
    removeFailureFor: key + "_payload",
  });
  await blockedPayload.submit();
  assert.equal(blockedPayload.result().className, "ok");
  assert.equal(blockedPayload.sessionData.has(key), false);
  assert.equal(blockedPayload.sessionData.has(key + "_payload"), true);
  await blockedPayload.submit();
  assert.equal(blockedPayload.posts.length, 1);
  assert.equal(blockedPayload.button.disabled, true);
  assert.equal(blockedPayload.result().className, "ok");
  assert.match(blockedPayload.result().textContent, /registrada no servidor/);
});

test("POST sem resposta expira, libera o botão e preserva nonce no replay", async () => {
  const h = createHarness([
    { waitForAbort: true },
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ], { testAbortDelayMs: 10 });
  await h.submit();
  assert.equal(h.posts.length, 1);
  assert.equal(h.result().className, "erro");
  assert.match(h.result().textContent, /mesmo identificador/);
  assert.equal(h.button.disabled, false);
  assert.equal(h.sessionData.has(h.key), true);
  assert.equal(h.sessionData.has(h.key + "_payload"), true);
  const original = h.posts[0];
  await h.submit();
  assert.equal(h.posts.length, 2);
  assert.deepEqual(h.posts[1], original);
  assert.equal(h.result().className, "ok");
  assert.equal(h.sessionData.has(h.key), false);
});

test("sem AbortController, POST sem resposta expira e repete nonce sem duplicacao", async () => {
  const h = createHarness([
    () => new Promise(() => {}),
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ], { noAbortController: true, testAbortDelayMs: 10 });
  await Promise.race([h.submit(), new Promise((_, reject) =>
    setTimeout(() => reject(new Error("NO_ABORT_TIMEOUT_NOT_HANDLED")), 180))]);
  assert.equal(h.posts.length, 1);
  assert.equal(h.button.disabled, false);
  assert.equal(h.result().className, "erro");
  assert.equal(h.sessionData.has(h.key), true);
  assert.equal(h.sessionData.has(h.key + "_payload"), true);
  const first = h.posts[0];
  await h.submit();
  assert.equal(h.posts.length, 2);
  assert.deepEqual(h.posts[1], first);
  assert.equal(h.result().className, "ok");
});

test("sem AbortController, JSON do recibo travado tambem expira e permite replay", async () => {
  const h = createHarness([
    () => ({ ok: true, status: 200, json: () => new Promise(() => {}) }),
    { body: { persisted: true, correct: true, official_status: "valid" } },
  ], { noAbortController: true, testAbortDelayMs: 10 });
  await Promise.race([h.submit(), new Promise((_, reject) =>
    setTimeout(() => reject(new Error("NO_ABORT_JSON_TIMEOUT_NOT_HANDLED")), 180))]);
  assert.equal(h.posts.length, 1);
  assert.equal(h.result().className, "erro");
  assert.equal(h.sessionData.has(h.key), true);
  await h.submit();
  assert.equal(h.posts.length, 2);
  assert.deepEqual(h.posts[1], h.posts[0]);
  assert.equal(h.result().className, "ok");
});

test("AbortController presente nao deixa JSON travado bloquear replay", async () => {
  const h = createHarness([
    () => ({ ok: true, status: 200, json: () => new Promise(() => {}) }),
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ], { testAbortDelayMs: 10 });
  await Promise.race([h.submit(), new Promise((_, reject) =>
    setTimeout(() => reject(new Error("JSON_STALLED_WITH_ABORT")), 180))]);
  assert.equal(h.posts.length, 1);
  assert.equal(h.result().className, "erro");
  assert.equal(h.button.disabled, false);
  assert.equal(h.sessionData.has(h.key), true);
  await h.submit();
  assert.deepEqual(h.posts[0], h.posts[1]);
  assert.equal(h.result().className, "ok");
});

test("HTTP nao-200 nao consome o nonce de idempotencia", async () => {
  const h = createHarness([{ ok: false, status: 503 }]);
  await h.submit();
  assert.equal(h.posts.length, 1);
  assert.match(h.result().textContent, /503/);
  assert.equal(h.sessionData.has(h.key), true);
});

test("persisted falso, corpo vazio e identidade divergente nao confirmam", async () => {
  for (const body of [
    { persisted: false, correct: true },
    {},
    { persisted: true, error: "conflict", correct: true },
    { persisted: true, question_id: "outra", correct: true },
    { persisted: true, client_attempt_id: "outro", correct: true },
    { persisted: true, ok: false, correct: true },
  ]) {
    const h = createHarness([{ body }]);
    await h.submit();
    assert.equal(h.result().className, "erro", JSON.stringify(body));
    assert.equal(h.sessionData.has(h.key), true, JSON.stringify(body));
  }
});

test("persisted true sem identidade explicita nao confirma, nem libera nonce", async () => {
  const bodies = [
    { persisted: true, correct: true },
    { persisted: true, question_id: "enem:2024:regular_nacional:d2:q133" },
    { persisted: true, client_attempt_id: "nonce-0002" },
    { persisted: true, question_id: null, client_attempt_id: "nonce-0002" },
    { persisted: true, question_id: "enem:2024:regular_nacional:d2:q133", client_attempt_id: null },
  ];
  for (const body of bodies) {
    const h = createHarness([{ body, rawBody: true }]);
    await h.submit();
    assert.equal(h.posts.length, 1, JSON.stringify(body));
    assert.equal(h.result().className, "erro", JSON.stringify(body));
    assert.equal(h.sessionData.has(h.key), true, JSON.stringify(body));
    assert.equal(h.localData.has("sistema_enem_primeira_enem:2024:regular_nacional:d2:q133"), false);
  }
});

test("persisted true sem recibo opaco do servidor nao confirma", async () => {
  const partial = [
    { persisted: true, correct: true },
    { persisted: true, attempt_receipt: null },
    { persisted: true, attempt_receipt: "" },
    { persisted: true, attempt_receipt: "   " },
    { persisted: true, attempt_receipt: "x" },
    { persisted: true, attempt_receipt: 12345 },
  ];
  for (const body of partial) {
    const h = createHarness([{
      body: {
        question_id: "enem:2024:regular_nacional:d2:q133",
        client_attempt_id: "nonce-0001",
        ...body,
      },
      rawBody: true,
    }]);
    await h.submit();
    assert.equal(h.posts.length, 1, JSON.stringify(body));
    assert.equal(h.result().className, "erro", JSON.stringify(body));
    assert.equal(h.sessionData.has(h.key), true, JSON.stringify(body));
    assert.equal(h.localData.has("sistema_enem_primeira_enem:2024:regular_nacional:d2:q133"), false);
  }
});

test("recibo presente confirma mesmo em replay idempotente", async () => {
  const h = createHarness([{
    body: { persisted: true, replayed: true, correct: false,
            attempt_receipt: "123e4567-e89b-12d3-a456-426614174000" },
  }]);
  await h.submit();
  assert.equal(h.result().className, "ok");
  assert.equal(h.sessionData.has(h.key), false);
});

test("recibo persistido de questao anulada libera nonce e confirma registro", async () => {
  const h = createHarness([{ body: { persisted: true, official_status: "annulled", correct: null } }]);
  await h.submit();
  assert.equal(h.result().className, "ok");
  assert.match(h.result().textContent, /anulada pelo INEP/);
  assert.equal(h.sessionData.has(h.key), false);
});

test("recibo positivo sem status oficial confiavel nunca inventa acerto ou anulacao", async () => {
  const inconsistent = [
    { correct: true },
    { official_status: "desconhecido", correct: true },
    { official_status: "valid", correct: null },
    { official_status: "annulled", correct: true },
  ];
  for (const body of inconsistent) {
    const h = createHarness([{ body: { persisted: true, ...body } }]);
    await h.submit();
    assert.equal(h.posts.length, 1, JSON.stringify(body));
    assert.equal(h.result().className, "ok", JSON.stringify(body));
    assert.match(h.result().textContent, /Resposta registrada no servidor/);
    assert.doesNotMatch(h.result().textContent, /Correta!|Incorreta|Questão anulada/);
    assert.equal(h.sessionData.has(h.key), false);
  }
});

test("gabarito opcional inconsistente nunca anuncia acerto ou erro contraditorio", async () => {
  const inconsistent = [
    { official_status: "valid", correct: true, official_answer: "B" },
    { official_status: "valid", correct: false, official_answer: "A" },
    { official_status: "valid", correct: true, official_answer: "?" },
    { official_status: "valid", correct: false, official_answer: "" },
    { official_status: "annulled", correct: null, official_answer: "A" },
  ];
  for (const detail of inconsistent) {
    const h = createHarness([{ body: { persisted: true, ...detail } }]);
    await h.submit();
    assert.equal(h.posts.length, 1, JSON.stringify(detail));
    assert.equal(h.result().className, "ok", JSON.stringify(detail));
    assert.match(h.result().textContent, /Resposta registrada no servidor/);
    assert.doesNotMatch(h.result().textContent, /Correta!|Incorreta|Questão anulada/);
    assert.equal(h.sessionData.has(h.key), false);
  }
  const coherent = [
    { official_status: "valid", correct: true, official_answer: "A", expected: /Correta!/ },
    { official_status: "valid", correct: false, official_answer: "B", expected: /Incorreta/ },
    { official_status: "valid", correct: true, expected: /Correta!/ },
  ];
  for (const { expected, ...detail } of coherent) {
    const h = createHarness([{ body: { persisted: true, ...detail } }]);
    await h.submit();
    assert.equal(h.result().className, "ok", JSON.stringify(detail));
    assert.match(h.result().textContent, expected);
  }
});

test("duplo clique enquanto a chamada esta pendente faz apenas um POST", async () => {
  let respond;
  const pending = new Promise((resolvePost) => { respond = resolvePost; });
  const h = createHarness([() => pending]);
  await h.ready();
  const first = h.submit();
  await new Promise((resolveTick) => setImmediate(resolveTick));
  const second = h.submit();
  await new Promise((resolveTick) => setImmediate(resolveTick));
  assert.equal(h.posts.length, 1);
  assert.equal(h.button.disabled, true);
  respond({ ok: true, status: 200, json: async () => ({
    persisted: true, correct: true,
    question_id: h.posts[0].question_id,
    client_attempt_id: h.posts[0].client_attempt_id,
    attempt_receipt: "123e4567-e89b-12d3-a456-426614174000",
  }) });
  await Promise.all([first, second]);
  assert.equal(h.button.disabled, true);
  assert.equal(h.posts.length, 1);
  assert.equal(h.result().className, "ok");
});

test("reenvio com alternativa ou confianca alterada nao reutiliza nonce com payload diferente", async () => {
  const h = createHarness([
    { invalidJson: true },
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ]);
  await h.submit();
  const nonce = h.posts[0].client_attempt_id;
  assert.equal(h.sessionData.has(h.key + "_payload"), true);
  h.option.value = "B";
  await h.submit();
  assert.equal(h.posts.length, 1);
  assert.match(h.result().textContent, /Restaure a seleção anterior/);
  h.option.value = "A";
  h.confidence.value = "4";
  await h.submit();
  assert.equal(h.posts.length, 1);
  h.confidence.value = "3";
  await h.submit();
  assert.equal(h.posts.length, 2);
  assert.equal(h.posts[1].client_attempt_id, nonce);
  assert.equal(h.posts[1].selected_option, "A");
  assert.equal(h.result().className, "ok");
  assert.equal(h.sessionData.has(h.key + "_payload"), false);
});

test("payload pendente sem nonce não cria nova tentativa nem POST", async () => {
  for (const missing of [null, ""]) {
    const key = "sistema_enem_attempt_enem:2024:regular_nacional:d2:q133";
    const storedPayload = JSON.stringify({
      selected_option: "A", confidence: 3,
      anon_session_id: "legacy-safe-session-12345678",
    });
    const sessionData = new Map([[key + "_payload", storedPayload]]);
    if (missing !== null) sessionData.set(key, missing);
    const localData = new Map([
      ["sistema_enem_anon_session", "legacy-safe-session-12345678"],
    ]);
    const h = createHarness([], { sessionData, localData });
    await h.submit();
    assert.equal(h.posts.length, 0, JSON.stringify({ missing }));
    assert.equal(h.result().className, "erro");
    assert.match(h.result().textContent, /envio pendente sem identificador local/);
    assert.equal(sessionData.get(key + "_payload"), storedPayload);
    assert.equal(sessionData.get(key) ?? null, missing);
    assert.equal(localData.has("sistema_enem_primeira_enem:2024:regular_nacional:d2:q133"), false);
  }
});

test("sem nonce e sem payload permanece permitido iniciar tentativa legítima", async () => {
  const sessionData = new Map(), localData = new Map();
  const h = createHarness([{ body: { persisted: true, correct: true } }], {
    sessionData, localData,
  });
  await h.submit();
  assert.equal(h.posts.length, 1);
  assert.equal(h.result().className, "ok");
  assert.equal(sessionData.has(h.key + "_payload"), false);
  assert.equal(sessionData.has(h.key), false);
});

test("sem armazenamento de sessao nao cria POST com nonce instavel", async () => {
  const h = createHarness([
    { body: { persisted: true, correct: true, official_status: "valid" } },
  ], { noSessionStorage: true });
  await h.submit();
  assert.equal(h.posts.length, 0);
  assert.equal(h.result().className, "erro");
  assert.match(h.result().textContent, /bloqueado para evitar duplicação/);
});

test("resposta nao confirmada nao cria primeira alternativa local; confirmacao cria", async () => {
  const h = createHarness([
    { body: { error: "not_found" } },
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ]);
  const firstKey = "sistema_enem_primeira_enem:2024:regular_nacional:d2:q133";
  await h.submit();
  assert.equal(h.localData.has(firstKey), false);
  assert.equal(h.posts.length, 1);
  await h.submit();
  assert.equal(h.localData.get(firstKey), "A");
});

test("falha no armazenamento da sessao anonima bloqueia POST e nao simula sucesso", async () => {
  const h = createHarness([
    { body: { persisted: true, correct: true } },
  ], { noLocalStorage: true });
  await h.submit();
  assert.equal(h.posts.length, 0);
  assert.equal(h.result().className, "erro");
  assert.match(h.result().textContent, /sessão anônima/);
});

test("recarregamento apos retorno invalido reutiliza nonce e payload idênticos", async () => {
  const localData = new Map();
  const sessionData = new Map();
  const a = createHarness([{ invalidJson: true }], { localData, sessionData });
  await a.submit();
  assert.equal(a.posts.length, 1);
  assert.equal(a.result().className, "erro");
  const original = a.posts[0];
  const b = createHarness([
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ], { localData, sessionData });
  await b.ready();
  assert.deepEqual(b.selectedControls(), { alternativas: ["A"], confianca: ["3"] });
  assert.match(b.result().textContent, /Envio anterior sem confirmação/);
  await b.submit();
  assert.equal(b.posts.length, 1);
  assert.deepEqual(b.posts[0], original);
  assert.equal(b.result().className, "ok");
  assert.equal(sessionData.has(b.key), false);
});

test("sessao anonima alterada nao restaura selecao pendente e nao dispara POST", async () => {
  const localData = new Map(), sessionData = new Map();
  const original = createHarness([{ invalidJson: true }], { localData, sessionData });
  await original.submit();
  localData.set("sistema_enem_anon_session", "sessao-alterada");
  const recovered = createHarness([], { localData, sessionData });
  await recovered.ready();
  assert.deepEqual(recovered.selectedControls(), { alternativas: [], confianca: [] });
  assert.equal(recovered.posts.length, 0);
});


test("filtro numerico invalido nunca e ignorado para escolher outra questao", async () => {
  for (const search of [
    "?ano=abc&numero=133",
    "?ano=0&numero=133",
    "?dia=1.5&numero=133",
    "?numero=abc&ano=2024",
    "?n=-1&ano=2024",
    "?ano=2024x&numero=133",
    "?ano=9007199254740993&numero=133",
    "?ano=&numero=133",
    "?id=q133&ano=abc",
  ]) {
    const h = createHarness([], { search });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, search);
    assert.match(h.meta(), /Filtros de ocorrência inválidos/, search);
    assert.equal(h.posts.length, 0, search);
  }
});

test("duplicidade e conflito em parametros da URL nao escolhem a primeira variante", async () => {
  for (const search of [
    "?ano=2024&ano=2025&numero=133",
    "?numero=133&n=134&ano=2024",
    "?numero=133&n=133&ano=2024",
    "?id=q133&id=q132",
    "?ano=2024&dia=2&dia=1&numero=133",
  ]) {
    const h = createHarness([], { search });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, search);
    assert.match(h.meta(), /duplicados ou conflitantes/, search);
    assert.equal(h.posts.length, 0, search);
  }
});

test("filtros textuais duplicados e identificador vazio nunca escolhem questão", async () => {
  for (const search of [
    "?caderno=cdamarelo&caderno=cdazul&ano=2024&numero=133",
    "?caderno=cdamarelo&caderno=cdamarelo&numero=133",
    "?cor=amarelo&cor=azul&ano=2024&numero=133",
    "?idioma=en&idioma=es&ano=2024&numero=133",
    "?id=&ano=2024&dia=2&numero=133",
    "?id=%20&ano=2024&dia=2&numero=133",
  ]) {
    const h = createHarness([], { search });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, search);
    assert.match(h.meta(), /Filtros de ocorrência inválidos/, search);
    assert.equal(h.posts.length, 0, search);
  }
});

test("consulta valida por numero ou alias n permanece suportada", async () => {
  for (const search of [
    "?ano=2024&dia=2&numero=133",
    "?ano=2024&dia=2&n=133",
    "?id=q133&ano=2024&numero=133",
  ]) {
    const h = createHarness([], { search });
    await h.ready();
    assert.equal(h.formHidden(), false, search);
  }
});

test("id inexistente nao permite fallback silencioso para ocorrencia unica", async () => {
  const h = createHarness([], { search: "?id=ID-INVALIDO&ano=2024&dia=2&numero=133" });
  await h.bootstrap();
  assert.match(h.meta(), /Identificador de questão não encontrado/);
  assert.equal(h.formHidden(), true);
  assert.equal(h.posts.length, 0);
});

test("id existente com filtros contraditorios nao seleciona outra questao", async () => {
  const h = createHarness([], { search: "?id=q133&ano=2025&dia=2&numero=133" });
  await h.bootstrap();
  assert.match(h.meta(), /não correspondem à mesma questão/);
  assert.equal(h.formHidden(), true);
  assert.equal(h.posts.length, 0);
});

test("sem id e sem filtros nao exibe a primeira questao arbitrariamente", async () => {
  const h = createHarness([], { search: "" });
  await h.bootstrap();
  assert.match(h.meta(), /Informe o identificador ou os filtros/);
  assert.equal(h.formHidden(), true);
  assert.equal(h.posts.length, 0);
});

test("fallback por ocorrencia unica permanece valido na ausencia de id", async () => {
  const h = createHarness([], { search: "?ano=2024&dia=2&caderno=cdamarelo&numero=133" });
  await h.ready();
  assert.equal(h.formHidden(), false);
  assert.equal(h.posts.length, 0);
});

test("id correto e filtros consistentes permanecem validos", async () => {
  const h = createHarness([], { search: "?id=q133&ano=2024&dia=2&numero=133" });
  await h.ready();
  assert.equal(h.formHidden(), false);
});

test("id direto duplicado nao seleciona arbitrariamente a primeira ocorrencia", async () => {
  const standard = {
    id: "q133", question_id: "enem:2024:regular_nacional:d2:q133",
    numero_oficial: 133, ano: 2024, prova: "ENEM",
    pagina: 15, area: "CN", fonte: "INEP", imagem: "assets/q133.png", data: "data/q133.json",
    occurrence: { ano: 2024, dia: 2, caderno: "cdamarelo", numero_oficial: 133 },
  };
  const duplicate = {
    ...standard,
    question_id: "enem:2025:regular_nacional:d2:q133",
    occurrence: { ano: 2025, dia: 2, caderno: "cdamarelo", numero_oficial: 133 },
  };
  const h = createHarness([], { search: "?id=q133", catalog: [standard, duplicate] });
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.equal(h.posts.length, 0);
});

test("alias textual ou objeto inválido não resolve ID por substring", async () => {
  const baseItem = {
    id: "q133", question_id: "enem:2024:regular_nacional:d2:q133",
    numero_oficial: 133, ano: 2024, prova: "ENEM", pagina: 15,
    area: "CN", fonte: "INEP", imagem: "assets/q133.png", data: "data/q133.json",
  };
  for (const aliases of ["alias-q132-extended", { value: "q132" }, 132]) {
    const h = createHarness([], {
      search: "?id=q132",
      catalog: [{ ...baseItem, aliases }],
    });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, JSON.stringify(aliases));
    assert.match(h.meta(), /Identificador de questão não encontrado/);
    assert.equal(h.posts.length, 0);
  }
});

test("alias em lista usa somente igualdade exata e não correspondência parcial", async () => {
  const base = {
    id: "q133", question_id: "enem:2024:regular_nacional:d2:q133",
    numero_oficial: 133, ano: 2024, prova: "ENEM", pagina: 15,
    area: "CN", fonte: "INEP", imagem: "assets/q133.png", data: "data/q133.json",
    sha256_imagem: FAKE_IMAGE_SHA,
    aliases: ["alias-q133-completo"],
  };
  const exact = createHarness([], {
    search: "?id=alias-q133-completo", catalog: [base],
  });
  await exact.ready();
  assert.equal(exact.formHidden(), false);
  const partial = createHarness([], {
    search: "?id=alias-q133", catalog: [base],
  });
  await partial.bootstrap();
  assert.equal(partial.formHidden(), true);
  assert.match(partial.meta(), /Identificador de questão não encontrado/);
  assert.equal(partial.posts.length, 0);
});

test("arquivo de alternativas nao pode pertencer a outra questao", async () => {
  const h = createHarness([], {
    questionData: {
      question_id: "enem:2024:regular_nacional:d2:q132",
      options: [..."ABCDE"].map((label) => ({ label, text: "Teste" })),
    },
  });
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /Alternativas incompatíveis/);
  assert.equal(h.posts.length, 0);
});

test("arquivo de alternativas sem identidade nao libera formulario", async () => {
  const h = createHarness([], {
    questionData: { options: [..."ABCDE"].map((label) => ({ label, text: "Teste" })) },
  });
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.equal(h.posts.length, 0);
});

test("alternativas duplicadas, ausentes ou com rotulo invalido nao liberam envio", async () => {
  const variations = ["AABDE", "ABCD", "ABCDF"];
  for (const labels of variations) {
    const h = createHarness([], {
      questionData: {
        question_id: "enem:2024:regular_nacional:d2:q133",
        options: [...labels].map((label) => ({ label, text: "Teste" })),
      },
    });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, labels);
    assert.match(h.meta(), /Alternativas incompatíveis/, labels);
    assert.equal(h.posts.length, 0, labels);
  }
});

test("alternativas fora da ordem A-E nao exibem formulario nem enviam resposta", async () => {
  for (const labels of ["BACDE", "ACBDE", "ABCED"]) {
    const h = createHarness([], {
      questionData: {
        question_id: "enem:2024:regular_nacional:d2:q133",
        options: [...labels].map((label) => ({ label, text: "Opcao de teste" })),
      },
    });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, labels);
    assert.match(h.meta(), /Alternativas incompat[ií]veis/, labels);
    assert.equal(h.posts.length, 0, labels);
  }
});

test("alternativa vazia ou so espacos nunca libera envio de resposta", async () => {
  for (const emptyText of ["", "   ", "\t\n"]) {
    const h = createHarness([], {
      questionData: {
        question_id: "enem:2024:regular_nacional:d2:q133",
        options: [..."ABCDE"].map((label) => ({
          label, text: label === "C" ? emptyText : "Opcao de teste",
        })),
      },
    });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, JSON.stringify(emptyText));
    assert.match(h.meta(), /Alternativas incompat[ií]veis/);
    assert.equal(h.posts.length, 0);
  }
});

test("alternativas validas e identidade correta permitem formulario", async () => {
  const h = createHarness([]);
  await h.ready();
  assert.equal(h.formHidden(), false);
});

test("referencias externas de alternativas e imagem bloqueiam formulario sem POST", async () => {
  for (const corrupt of [
    { data: "https://example.invalid/questao.json" },
    { imagem: "https://example.invalid/questao.png" },
    { imagem_texto: "https://example.invalid/base.png" },
  ]) {
    const item = {
      id: "q133", question_id: "enem:2024:regular_nacional:d2:q133",
      numero_oficial: 133, ano: 2024, prova: "ENEM", pagina: 15,
      area: "CN", fonte: "INEP", imagem: "assets/q133.png", data: "data/q133.json",
      ...corrupt,
    };
    const h = createHarness([], { catalog: [item] });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, JSON.stringify(corrupt));
    assert.match(h.meta(), /Referências de arquivos/, JSON.stringify(corrupt));
    assert.equal(h.posts.length, 0);
  }
});

test("travessia de diretórios e query strings nos recursos não liberam envio", async () => {
  for (const corrupt of [
    { data: "data/../private.json" },
    { data: "data/q133.json?token=1" },
    { imagem: "assets/../outside.png" },
    { imagem_texto: "//example.invalid/path.png" },
  ]) {
    const item = {
      id: "q133", question_id: "enem:2024:regular_nacional:d2:q133",
      numero_oficial: 133, ano: 2024, prova: "ENEM", pagina: 15,
      area: "CN", fonte: "INEP", imagem: "assets/q133.png", data: "data/q133.json",
      ...corrupt,
    };
    const h = createHarness([], { catalog: [item] });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, JSON.stringify(corrupt));
    assert.match(h.meta(), /Referências de arquivos/, JSON.stringify(corrupt));
    assert.equal(h.posts.length, 0);
  }
});

test("caminhos de recursos locais esperados continuam funcionando", async () => {
  const h = createHarness([]);
  await h.ready();
  assert.equal(h.formHidden(), false);
});

test("IDs recém-gerados respeitam as restrições da candidata privada v15", async () => {
  const h = createHarness([{ body: { persisted: true, correct: false } }]);
  await h.submit();
  assert.equal(h.posts.length, 1);
  const body = h.posts[0];
  assert.match(body.client_attempt_id, /^[A-Za-z0-9][A-Za-z0-9_-]{7,79}$/);
  assert.match(body.anon_session_id, /^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$/);
  assert.equal(h.result().className, "ok");
});

test("sessão anônima preexistente inválida impede POST sem alterar dados", async () => {
  for (const invalid of [
    "curta", "=HYPERLINK(foo)", "sessao.com.pontos", "A".repeat(129),
  ]) {
    const localData = new Map([["sistema_enem_anon_session", invalid]]);
    const h = createHarness([], { localData });
    await h.submit();
    assert.equal(h.posts.length, 0, invalid);
    assert.equal(h.result().className, "erro", invalid);
    assert.equal(localData.get("sistema_enem_anon_session"), invalid);
    assert.equal(localData.has("sistema_enem_primeira_enem:2024:regular_nacional:d2:q133"), false);
  }
});

test("nonce local corrompido impede POST e mantém a tentativa pendente intacta", async () => {
  for (const invalid of ["curto", "=IMPORTXML(foo)", "x".repeat(81), "A/B"]) {
    const sessionData = new Map();
    const key = "sistema_enem_attempt_enem:2024:regular_nacional:d2:q133";
    const payloadKey = key + "_payload";
    sessionData.set(key, invalid);
    sessionData.set(payloadKey, "TESTE_PENDENTE_PRESERVADO");
    const h = createHarness([], { sessionData });
    await h.submit();
    assert.equal(h.posts.length, 0, invalid);
    assert.equal(h.result().className, "erro", invalid);
    assert.match(h.result().textContent, /Identificador de tentativa local inválido/);
    assert.equal(sessionData.get(key), invalid);
    assert.equal(sessionData.get(payloadKey), "TESTE_PENDENTE_PRESERVADO");
  }
});

test("identificadores válidos anteriormente armazenados seguem idempotentes", async () => {
  const sessionData = new Map();
  const localData = new Map();
  const id = "legacy-safe-id-123456789";
  const sid = "legacy-safe-session-123456789";
  const key = "sistema_enem_attempt_enem:2024:regular_nacional:d2:q133";
  sessionData.set(key, id);
  localData.set("sistema_enem_anon_session", sid);
  const h = createHarness([{ body: { persisted: true, correct: false } }], {
    sessionData, localData,
  });
  await h.submit();
  assert.equal(h.posts.length, 1);
  assert.equal(h.posts[0].client_attempt_id, id);
  assert.equal(h.posts[0].anon_session_id, sid);
  assert.equal(h.result().className, "ok");
});

test("recibo confirmado nao permite segundo POST acidental na mesma tela", async () => {
  const h = createHarness([
    { body: { persisted: true, correct: true, official_status: "valid" } },
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ]);
  await h.submit();
  assert.equal(h.posts.length, 1);
  assert.equal(h.result().className, "ok");
  assert.equal(h.button.disabled, true, "após recibo confirmado, botão de registrar fica desabilitado");
  await h.submit();
  assert.equal(h.posts.length, 1, "novo nonce/POST para o mesmo clique após confirmação deve ser evitado");
  assert.match(h.result().textContent, /registrad|confirmad/i);
});

test("recibo confirmado bloqueia novo POST mesmo quando a limpeza local falha", async () => {
  const key = "sistema_enem_attempt_enem:2024:regular_nacional:d2:q133";
  const receipt = { body: { persisted: true, correct: true, official_status: "valid" } };
  for (const failedKey of [key, key + "_payload"]) {
    const h = createHarness([receipt, receipt], { removeFailureFor: failedKey });
    await h.submit();
    assert.equal(h.posts.length, 1);
    assert.equal(h.result().className, "ok");
    assert.equal(h.button.disabled, true, "recibo positivo precisa bloquear envio mesmo sob erro no storage");
    await h.submit();
    assert.equal(h.posts.length, 1, "nao deve fazer replay desnecessario após recibo confirmado");
    assert.match(h.result().textContent, /registrad|confirmad/i);
  }
});


test("campos de resposta ficam imutaveis enquanto POST pendente e ate confirmar", async () => {
  let respond;
  const h = createHarness([() => new Promise((resolve) => { respond = resolve; })]);
  await h.ready();
  const fields = h.formInputs();
  assert.equal(fields.length, 10);
  assert.ok(fields.every((field) => field.disabled === false));
  const first = h.submit();
  await new Promise((next) => setImmediate(next));
  assert.equal(h.posts.length, 1);
  assert.ok(fields.every((field) => field.disabled === true),
    "alternativas e confianca devem estar bloqueadas enquanto o envio aguarda resposta");
  respond({ ok: true, status: 200, json: async () => ({
    persisted: true, correct: true,
    question_id: h.posts[0].question_id,
    client_attempt_id: h.posts[0].client_attempt_id,
    attempt_receipt: "123e4567-e89b-12d3-a456-426614174000",
  }) });
  await first;
  assert.ok(fields.every((field) => field.disabled === true),
    "formulario deve permanecer bloqueado apos recibo positivo");
  assert.equal(h.button.disabled, true);
  assert.equal(h.posts.length, 1);
});

test("campos de resposta permanecem bloqueados apos HTTP falho para replay imutavel", async () => {
  const h = createHarness([
    { ok: false, status: 503 },
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ]);
  await h.submit();
  const fields = h.formInputs();
  assert.equal(h.result().className, "erro");
  assert.ok(fields.every((field) => field.disabled === true),
    "envio incerto ainda pode ter sido salvo; manter alternativa e confiança originais");
  assert.equal(h.button.disabled, false);
  const previous = h.posts[0].client_attempt_id;
  await h.submit();
  assert.equal(h.posts[1].client_attempt_id, previous);
  assert.ok(fields.every((field) => field.disabled === true));
});


test("recarregamento com envio pendente bloqueia campos antes do replay", async () => {
  const localData = new Map();
  const sessionData = new Map();
  const before = createHarness([{ invalidJson: true }], { localData, sessionData });
  await before.submit();
  assert.equal(before.posts.length, 1);
  const original = before.posts[0];
  const after = createHarness([
    { body: { persisted: true, correct: true, official_status: "valid" } },
  ], { localData, sessionData });
  await after.ready();
  assert.deepEqual(after.selectedControls(), { alternativas: ["A"], confianca: ["3"] });
  assert.ok(after.formInputs().every((field) => field.disabled === true),
    "nao liberar escolha diferente de payload imutavel ao restaurar o envio incerto");
  assert.equal(after.button.disabled, false);
  await after.submit();
  assert.equal(after.posts.length, 1);
  assert.deepEqual(after.posts[0], original);
  assert.equal(after.result().className, "ok");
});


test("nonce e assinatura apagados apos POST sem recibo nunca geram novo envio", async () => {
  const h = createHarness([
    { ok: false, status: 503 },
    { body: { persisted: true, correct: true, official_status: "valid" } },
  ]);
  await h.submit();
  assert.equal(h.posts.length, 1);
  const original = h.posts[0].client_attempt_id;
  h.sessionData.delete(h.key);
  h.sessionData.delete(h.key + "_payload");
  await h.submit();
  assert.equal(h.posts.length, 1,
    "o mesmo formulário não pode gerar novo nonce quando o storage foi apagado");
  assert.equal(h.result().className, "erro");
  assert.match(h.result().textContent, /armazenamento.*alterado|bloqueado/i);
  assert.equal(h.posts[0].client_attempt_id, original);
});

test("nonce modificado apos POST incerto impede replay com nova identidade", async () => {
  const h = createHarness([
    { invalidJson: true },
    { body: { persisted: true, correct: true, official_status: "valid" } },
  ]);
  await h.submit();
  assert.equal(h.posts.length, 1);
  const original = h.posts[0].client_attempt_id;
  h.sessionData.set(h.key, "outro-nonce-0000");
  await h.submit();
  assert.equal(h.posts.length, 1,
    "o mesmo formulário não deve substituir o nonce de tentativa incerta");
  assert.equal(h.result().className, "erro");
  assert.match(h.result().textContent, /armazenamento.*alterado|bloqueado/i);
  assert.equal(h.posts[0].client_attempt_id, original);
});


test("recarrega envio incerto e apaga nonce depois de restaurar: nao duplica", async () => {
  const localData = new Map();
  const sessionData = new Map();
  const originalPage = createHarness([{ ok: false, status: 503 }], { localData, sessionData });
  await originalPage.submit();
  assert.equal(originalPage.posts.length, 1);
  assert.ok(sessionData.has(originalPage.key));
  assert.ok(sessionData.has(originalPage.key + "_payload"));
  const recoveredPage = createHarness([
    { body: { persisted: true, correct: true, official_status: "valid" } },
  ], { localData, sessionData });
  await recoveredPage.ready();
  assert.deepEqual(recoveredPage.selectedControls(), { alternativas: ["A"], confianca: ["3"] });
  assert.ok(recoveredPage.formInputs().every((field) => field.disabled));
  sessionData.delete(recoveredPage.key);
  sessionData.delete(recoveredPage.key + "_payload");
  await recoveredPage.submit();
  assert.equal(recoveredPage.posts.length, 0,
    "apos restaurar uma tentativa potencialmente persistida, limpar storage nao pode criar segundo POST");
  assert.equal(recoveredPage.result().className, "erro");
  assert.match(recoveredPage.result().textContent, /armazenamento local.*alterado ou apagado/i);
});

test("recarrega envio incerto e adultera nonce depois de restaurar: nao duplica", async () => {
  const localData = new Map();
  const sessionData = new Map();
  const firstPage = createHarness([{ invalidJson: true }], { localData, sessionData });
  await firstPage.submit();
  assert.equal(firstPage.posts.length, 1);
  const originalNonce = firstPage.posts[0].client_attempt_id;
  const recoveredPage = createHarness([
    { body: { persisted: true, correct: false, official_status: "valid" } },
  ], { localData, sessionData });
  await recoveredPage.ready();
  assert.deepEqual(recoveredPage.selectedControls(), { alternativas: ["A"], confianca: ["3"] });
  sessionData.set(recoveredPage.key, "novo-nonce-00002");
  await recoveredPage.submit();
  assert.equal(recoveredPage.posts.length, 0,
    "nonce adulterado apos reload nao pode substituir o identificador original");
  assert.equal(firstPage.posts[0].client_attempt_id, originalNonce);
  assert.equal(recoveredPage.result().className, "erro");
  assert.match(recoveredPage.result().textContent, /armazenamento local.*alterado ou apagado/i);
});


test("catalogo publico malformado falha fechado sem excecao, POST ou formulario", async () => {
  const variants = [
    ["null", null],
    ["topLevelArray", []],
    ["missingItems", {}],
    ["itemsObject", { items: { id: "q133" } }],
    ["nullRow", { items: [null] }],
    ["stringRow", { items: ["q133"] }],
    ["missingIdentity", { items: [{}] }],
    ["emptyIdentity", { items: [{ id: "", question_id: "" }] }],
  ];
  for (const [label, catalogResponse] of variants) {
    const h = createHarness([], { catalogResponse });
    await h.bootstrap();
    assert.equal(h.formHidden(), true, label);
    assert.match(h.meta(), /Cat[aá]logo p[uú]blico inv[aá]lido/i, label);
    assert.equal(h.posts.length, 0, label);
  }
});

test("catalogo publico vazio conserva erro de questao ausente sem POST", async () => {
  const h = createHarness([], { catalogResponse: { items: [] } });
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /Identificador de quest[aã]o n[aã]o encontrado/i);
  assert.equal(h.posts.length, 0);
});


test("GET 503 com JSON valido no catalogo nunca permite responder", async () => {
  const h = createHarness([], { catalogHttpStatus: 503 });
  await h.bootstrap();
  assert.equal(h.formHidden(), true, "HTTP 503 nao e catalogo elegivel");
  assert.match(h.meta(), /N[aã]o foi poss[ií]vel carregar o cat[aá]logo p[uú]blico/i);
  assert.equal(h.posts.length, 0);
});

test("GET 503 com alternativas JSON validas nunca libera resposta", async () => {
  const h = createHarness([], { dataHttpStatus: 503 });
  await h.bootstrap();
  assert.equal(h.formHidden(), true, "HTTP 503 nao e resposta de alternativas utilizavel");
  assert.match(h.meta(), /N[aã]o foi poss[ií]vel carregar as alternativas/i);
  assert.equal(h.posts.length, 0);
});


test("imagem oficial 404 bloqueia formulario antes de registrar resposta", async () => {
  const h = createHarness([], { imageDecodeFailureFor: "enunciado" });
  await h.bootstrap();
  assert.equal(h.formHidden(), true, "foto oficial indisponivel deve bloquear formulario");
  assert.match(h.meta(), /N[aã]o foi poss[ií]vel carregar a imagem oficial/i);
  assert.equal(h.posts.length, 0);
});

test("imagem de texto-base 404 bloqueia formulario antes de registrar resposta", async () => {
  const h = createHarness([], { withTextBase: true,
    imageDecodeFailureFor: "enunciado_texto" });
  await h.bootstrap();
  assert.equal(h.formHidden(), true, "texto-base indispensavel indisponivel bloqueia envio");
  assert.match(h.meta(), /N[aã]o foi poss[ií]vel carregar a imagem oficial/i);
  assert.equal(h.posts.length, 0);
});


test("imagem oficial nunca termina: prazo de carregamento impede envio sem travar pagina", async () => {
  const h = createHarness([], {
    imageDecodeHangFor: "enunciado", testImageTimeoutDelayMs: 10,
  });
  await new Promise((resolveTick) => setTimeout(resolveTick, 45));
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /O carregamento da imagem oficial demorou demais/i);
  assert.equal(h.posts.length, 0);
});

test("texto-base nunca termina: prazo de carregamento impede resposta parcial", async () => {
  const h = createHarness([], {
    withTextBase: true,
    imageDecodeHangFor: "enunciado_texto", testImageTimeoutDelayMs: 10,
  });
  await new Promise((resolveTick) => setTimeout(resolveTick, 45));
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /O carregamento da imagem oficial demorou demais/i);
  assert.equal(h.posts.length, 0);
});


test("PNG valido substituido por outra imagem valida nao habilita formulario", async () => {
  const h = createHarness([], { assetBytesOverride: {
    "assets/q133.png": Buffer.from("imagem-valida-diferente-do-arquivo-oficial"),
  } });
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /N[aã]o foi poss[ií]vel confirmar a integridade da imagem oficial/i);
  assert.equal(h.posts.length, 0);
});

test("texto-base trocado sem alterar PNG principal nao habilita formulario", async () => {
  const h = createHarness([], { withTextBase: true, assetBytesOverride: {
    "assets/texto-ficticio.png": Buffer.from("texto-base-alterado"),
  } });
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /N[aã]o foi poss[ií]vel confirmar a integridade da imagem oficial/i);
  assert.equal(h.posts.length, 0);
});

test("sem WebCrypto nao assumir autenticidade das imagens nem permitir POST", async () => {
  const h = createHarness([], { noWebCrypto: true });
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /N[aã]o foi poss[ií]vel confirmar a integridade da imagem oficial/i);
  assert.equal(h.posts.length, 0);
});


test("sem API a primeira resposta e congelada no navegador sem simular nova gravacao", async () => {
  const h = createHarness([], { apiDisabled: true });
  await h.submit();
  const firstKey = "sistema_enem_primeira_enem:2024:regular_nacional:d2:q133";
  assert.equal(h.localData.get(firstKey), "A");
  assert.match(h.result().textContent, /primeira resposta.*A.*apenas neste navegador/i);
  assert.ok(h.formInputs().every((node) => node.disabled));
  assert.equal(h.button.disabled, true);
  h.option.value = "B";
  await h.submit();
  assert.equal(h.localData.get(firstKey), "A", "nao sobrescrever primeira resposta");
  assert.match(h.result().textContent, /primeira resposta.*A.*apenas neste navegador/i,
    "apos clique posterior, a mensagem ainda precisa refletir A, nao B");
  assert.equal(h.posts.length, 0);
});

test("sem API apos reload recupera e bloqueia primeira resposta persistida", async () => {
  const localData = new Map([
    ["sistema_enem_primeira_enem:2024:regular_nacional:d2:q133", "A"],
  ]);
  const h = createHarness([], { apiDisabled: true, localData });
  await h.bootstrap();
  assert.deepEqual(h.selectedControls().alternativas, ["A"]);
  assert.ok(h.formInputs().every((node) => node.disabled));
  assert.equal(h.button.disabled, true);
  assert.match(h.result().textContent, /primeira resposta.*A.*apenas neste navegador/i);
  h.option.value = "B";
  await h.submit();
  assert.equal(localData.get("sistema_enem_primeira_enem:2024:regular_nacional:d2:q133"), "A");
  assert.match(h.result().textContent, /primeira resposta.*A.*apenas neste navegador/i);
  assert.equal(h.posts.length, 0);
});

test("sem API resposta local corrompida bloqueia formulario em vez de afirmar registro", async () => {
  const localData = new Map([
    ["sistema_enem_primeira_enem:2024:regular_nacional:d2:q133", "G"],
  ]);
  const h = createHarness([], { apiDisabled: true, localData });
  await h.bootstrap();
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /Resposta local inv[aá]lida/i);
  assert.equal(h.posts.length, 0);
});


test("pagina no BFCache nao pode revogar imagem do enunciado verificado", async () => {
  const h = createHarness([], { apiDisabled: true });
  await h.ready();
  h.dispatchPagehide(true);
  assert.deepEqual(h.revokedImageBlobs, [],
    "pagehide persisted=true conserva os blobs durante volta pelo historico");
  h.dispatchPagehide(false);
  assert.deepEqual(h.revokedImageBlobs, ["blob:simulated-image-qa-1"],
    "saida real da pagina revoga exatamente uma URL autenticada");
  h.dispatchPagehide(false);
  assert.equal(h.revokedImageBlobs.length, 1,
    "evento repetido nao revoga a mesma URL duas vezes");
  assert.equal(h.posts.length, 0);
});

test("pagina com texto-base no BFCache preserva dois PNGs e limpa na saida real", async () => {
  const h = createHarness([], { apiDisabled: true, withTextBase: true });
  await h.ready();
  h.dispatchPagehide(true);
  assert.deepEqual(h.revokedImageBlobs, []);
  h.dispatchPagehide(false);
  assert.deepEqual([...h.revokedImageBlobs].sort(),
    ["blob:simulated-image-qa-1", "blob:simulated-image-qa-2"]);
  assert.equal(h.posts.length, 0);
});


test("duas abas sem API preservam a primeira resposta mesmo com aba atrasada", async () => {
  const shared = new Map();
  const first = createHarness([], {apiDisabled:true, localData:shared});
  const delayed = createHarness([], {apiDisabled:true, localData:shared});
  await first.ready();
  await delayed.ready();
  await first.submit();
  const firstKey = "sistema_enem_primeira_enem:2024:regular_nacional:d2:q133";
  assert.equal(shared.get(firstKey), "A");
  delayed.option.value = "B";
  await delayed.submit();
  assert.equal(shared.get(firstKey), "A", "aba atrasada nao deve sobrescrever A com B");
  assert.deepEqual(delayed.selectedControls().alternativas, ["A"]);
  assert.ok(delayed.formInputs().every((node) => node.disabled));
  assert.match(delayed.result().textContent, /primeira resposta A guardada apenas neste navegador/i);
  assert.equal(first.posts.length + delayed.posts.length, 0);
});

test("evento storage sincroniza primeira resposta entre abas antes de enviar", async () => {
  const shared = new Map();
  const first = createHarness([], {apiDisabled:true, localData:shared});
  const other = createHarness([], {apiDisabled:true, localData:shared});
  await first.ready();
  await other.ready();
  await first.submit();
  const firstKey = "sistema_enem_primeira_enem:2024:regular_nacional:d2:q133";
  other.dispatchStorage(firstKey, "A");
  assert.deepEqual(other.selectedControls().alternativas, ["A"]);
  assert.ok(other.formInputs().every((node) => node.disabled));
  assert.equal(other.button.disabled, true);
  assert.match(other.result().textContent, /primeira resposta A guardada apenas neste navegador/i);
  assert.equal(first.posts.length + other.posts.length, 0);
});

test("aba atrasada nao substitui primeira resposta local corrompida por nova opcao", async () => {
  const shared = new Map();
  const delayed = createHarness([], {apiDisabled:true, localData:shared});
  await delayed.ready();
  const firstKey = "sistema_enem_primeira_enem:2024:regular_nacional:d2:q133";
  shared.set(firstKey, "G");
  delayed.option.value = "B";
  await delayed.submit();
  assert.equal(shared.get(firstKey), "G", "nao sobrescrever registro suspeito silenciosamente");
  assert.equal(delayed.formHidden(), true);
  assert.match(delayed.meta(), /Resposta local inv[aá]lida/i);
  assert.equal(delayed.posts.length, 0);
});


test("sem Web Locks nao registra primeira resposta local sem garantia de exclusividade", async () => {
  const h = createHarness([], {apiDisabled:true, noWebLocks:true});
  await h.submit();
  assert.equal(h.localData.size, 0, "nunca gravar a primeira resposta sem exclusividade");
  assert.match(h.result().textContent, /bloqueio seguro|navegador atualizado/i);
  assert.equal(h.posts.length, 0);
});

test("falha na aquisicao do lock preserva resposta vazia e oferece nova tentativa", async () => {
  const lockManager = {async request() {throw new Error("Lock unavailable");}};
  const h = createHarness([], {apiDisabled:true,lockManager});
  await h.submit();
  assert.equal(h.localData.size, 0);
  assert.match(h.result().textContent, /bloqueio seguro|tent[e]? novamente/i);
  assert.equal(h.button.disabled, false);
  assert.equal(h.posts.length, 0);
});

test("duas abas concorrentes solicitam lock exclusivo por identidade canonica", async () => {
  const shared = new Map();
  const requested = [];
  let tail = Promise.resolve();
  let unlockFirst;
  const holdFirst = new Promise((resolve) => {unlockFirst = resolve;});
  let lockedFirst;
  const acquiredFirst = new Promise((resolve) => {lockedFirst = resolve;});
  const lockManager = {
    request(name,opts,callback) {
      requested.push({name,mode:opts.mode});
      const prev = tail;
      let release;
      tail = new Promise((resolve) => {release = resolve;});
      const myIndex = requested.length;
      return (async () => {
        await prev;
        try {
          if (myIndex === 1) { lockedFirst(); await holdFirst; }
          return await callback({name,mode:opts.mode});
        } finally { release(); }
      })();
    },
  };
  const a = createHarness([], {apiDisabled:true,localData:shared,lockManager});
  const b = createHarness([], {apiDisabled:true,localData:shared,lockManager});
  await Promise.all([a.ready(), b.ready()]);
  a.option.value = "A";
  b.option.value = "B";
  const sA = a.submit();
  const sB = b.submit();
  // submit() espera uma volta do event loop de bootstrap no harness VM.
  // Dar tempo as duas abas para pedirem o Web Lock antes da primeira liberacao.
  for (let tick = 0; tick < 8 && requested.length === 0; tick += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  // Antes do fim do primeiro lock, a outra aba ainda nao pode salvar nada.
  if (requested.length > 0) await acquiredFirst;
  assert.equal(shared.size,0);
  assert.ok(requested.length>=1,"a submissao local deve pedir lock exclusivo");
  unlockFirst();
  await Promise.all([sA,sB]);
  assert.deepEqual(requested.map(x=>x.mode), ["exclusive","exclusive"]);
  assert.equal(requested[0].name,requested[1].name,"a mesma questao deve compartilhar um lock");
  assert.match(requested[0].name,/enem:2024:regular_nacional:d2:q133/);
  assert.equal(shared.get("sistema_enem_primeira_enem:2024:regular_nacional:d2:q133"),"A");
  assert.match(b.result().textContent,/Primeira resposta A guardada apenas neste navegador/);
  assert.equal(a.posts.length+b.posts.length,0);
});

test("sem AbortController nao adquirir Web Lock que pode bloquear o botao indefinidamente", async () => {
  let calls = 0;
  const lockManager = { request(_name, _opts, callback) {
    calls += 1;
    return callback();
  } };
  const h = createHarness([], { apiDisabled: true, noAbortController: true, lockManager });
  await h.submit();
  assert.equal(calls, 0, "sem cancelamento seguro nao pedir lock");
  assert.equal(h.localData.size, 0);
  assert.equal(h.button.disabled, false);
  assert.match(h.result().textContent, /cancelar|cancelamento|seguro/i);
  assert.equal(h.posts.length, 0);
});

test("Web Lock travado expira sem gravar; nova tentativa preserva primeira escolha", async () => {
  let calls = 0;
  let aborts = 0;
  const lockManager = {
    request(_name, opts, callback) {
      calls += 1;
      if (calls !== 1) return callback();
      assert.ok(opts.signal, "espera pelo lock precisa de AbortSignal");
      return new Promise((_, reject) => {
        opts.signal.addEventListener("abort", () => {
          aborts += 1;
          reject(new Error("AbortError"));
        }, { once: true });
      });
    },
  };
  const h = createHarness([], { apiDisabled: true, lockManager, testAbortDelayMs: 12 });
  await h.submit();
  assert.equal(aborts, 1, "Web Locks deve ter a espera cancelada no prazo");
  assert.equal(h.localData.size, 0, "nenhuma resposta local antes de obter lock");
  assert.equal(h.button.disabled, false, "novo envio deve continuar disponivel");
  assert.match(h.result().textContent, /tempo|esgotad|demorou/i);
  assert.equal(h.posts.length, 0);
  await h.submit();
  assert.equal(calls, 2);
  assert.equal(h.localData.get("sistema_enem_primeira_enem:2024:regular_nacional:d2:q133"), "A");
  assert.equal(h.button.disabled, true);
  assert.equal(h.posts.length, 0);
});

test("modo local congela alternativa e confianca durante espera pelo Web Lock", async () => {
  let entered;
  const started = new Promise(resolve => { entered = resolve; });
  let release;
  const lockManager = {
    request(_name, _opts, callback) {
      return new Promise((resolve, reject) => {
        release = () => Promise.resolve().then(callback).then(resolve, reject);
        entered();
      });
    },
  };
  const h = createHarness([], { apiDisabled: true, lockManager });
  const submit = h.submit();
  await started;
  assert.equal(h.localData.size, 0);
  assert.equal(h.button.disabled, true);
  assert.ok(h.formInputs().every(node => node.disabled),
    "opcoes devem ficar inalteraveis durante a fila do Web Lock");
  release();
  await submit;
  assert.equal(h.localData.get("sistema_enem_primeira_enem:2024:regular_nacional:d2:q133"), "A");
  assert.ok(h.formInputs().every(node => node.disabled));
  assert.equal(h.posts.length, 0);
});

test("falha no Web Lock restaura campos para nova tentativa sem registro", async () => {
  let entered;
  const started = new Promise(resolve => { entered = resolve; });
  let fail;
  const lockManager = {
    request() {
      return new Promise((_, reject) => {
        fail = () => reject(new Error("lock falhou"));
        entered();
      });
    },
  };
  const h = createHarness([], { apiDisabled: true, lockManager });
  const submit = h.submit();
  await started;
  assert.ok(h.formInputs().every(node => node.disabled),
    "campos de resposta precisam congelar durante tentativa local");
  fail();
  await submit;
  assert.equal(h.localData.size, 0);
  assert.ok(h.formInputs().every(node => !node.disabled),
    "apos falha os controles devem voltar ao estado editavel");
  assert.equal(h.button.disabled, false);
  assert.match(h.result().textContent, /Tente novamente/i);
  assert.equal(h.posts.length, 0);
});

test("evento storage vence falha tardia do Web Lock sem contradizer primeira resposta", async () => {
  const shared = new Map();
  let start;
  const entered = new Promise(resolve => { start = resolve; });
  let fail;
  const lockManager = { request() {
    return new Promise((_, reject) => {
      fail = () => reject(new Error("AbortError"));
      start();
    });
  }};
  const h = createHarness([], { apiDisabled: true, lockManager, localData: shared });
  const pending = h.submit();
  await entered;
  assert.equal(h.button.disabled, true);
  const key = "sistema_enem_primeira_enem:2024:regular_nacional:d2:q133";
  shared.set(key, "A");
  h.dispatchStorage(key, "A");
  assert.match(h.result().textContent, /Primeira resposta A guardada apenas neste navegador/);
  fail();
  await pending;
  assert.match(h.result().textContent, /Primeira resposta A guardada apenas neste navegador/,
    "falha tardia da fila nao pode negar registro ja confirmado por outra aba");
  assert.ok(h.formInputs().every(x => x.disabled));
  assert.equal(h.button.disabled, true);
  assert.equal(shared.get(key), "A");
  assert.equal(h.posts.length, 0);
});

test("evento storage corrompido durante fila nao perde aviso de integridade", async () => {
  const shared = new Map();
  let start;
  const entered = new Promise(resolve => { start = resolve; });
  let fail;
  const lockManager = { request() {
    return new Promise((_, reject) => {
      fail = () => reject(new Error("AbortError"));
      start();
    });
  }};
  const h = createHarness([], { apiDisabled: true, lockManager, localData: shared });
  const pending = h.submit();
  await entered;
  const key = "sistema_enem_primeira_enem:2024:regular_nacional:d2:q133";
  shared.set(key, "G");
  h.dispatchStorage(key, "G");
  assert.equal(h.formHidden(), true);
  assert.match(h.meta(), /Resposta local inv[aá]lida/i);
  fail();
  await pending;
  assert.match(h.meta(), /Resposta local inv[aá]lida/i);
  assert.equal(h.formHidden(), true);
  assert.equal(shared.get(key), "G");
  assert.equal(h.posts.length, 0);
});
