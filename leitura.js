function chaveOrigemPagina(item) {
  return JSON.stringify([item.prova, item.fonte]);
}

function alternativaLocal(valor) {
  return typeof valor === "string" && /^[A-E]$/.test(valor) ? valor : null;
}

function chavePrimeiraRespostaLocal(id) {
  return "sistema_enem_primeira_" + id;
}

function lerPrimeiraRespostaLocal(id) {
  try { return alternativaLocal(localStorage.getItem(chavePrimeiraRespostaLocal(id))); }
  catch (_) { return null; }
}

function registrarPrimeiraRespostaLocal(id, alternativa) {
  if (!alternativaLocal(alternativa)) return null;
  try {
    const chave = chavePrimeiraRespostaLocal(id);
    const registrada = localStorage.getItem(chave);
    if (registrada !== null) return alternativaLocal(registrada);
    localStorage.setItem(chave, alternativa);
    return alternativaLocal(localStorage.getItem(chave));
  } catch (_) {
    return null;
  }
}

function interpretarRascunho(valor) {
  try {
    const rascunho = JSON.parse(valor);
    return rascunho && typeof rascunho === "object" && !Array.isArray(rascunho) ? rascunho : null;
  } catch (_) { return null; }
}

function selecaoDaLeitura(id) {
  try {
    const rascunho = interpretarRascunho(localStorage.getItem("sistema_enem_rascunho_v1_" + id));
    return alternativaLocal(rascunho?.selected_option) ?? lerPrimeiraRespostaLocal(id);
  } catch (_) { return null; }
}

function guardarSelecaoDaLeitura(id, alternativa) {
  if (!alternativaLocal(alternativa)) return false;
  try {
    const chave = "sistema_enem_rascunho_v1_" + id;
    const rascunho = interpretarRascunho(localStorage.getItem(chave));
    const atualizado = JSON.stringify({ ...rascunho, selected_option: alternativa });
    localStorage.setItem(chave, atualizado);
    return localStorage.getItem(chave) === atualizado;
  } catch (_) { return false; }
}

function elementoDeLeitura(tag, texto, classe) {
  const elemento = document.createElement(tag);
  if (texto) elemento.textContent = texto;
  if (classe) elemento.className = classe;
  return elemento;
}

function imagemDeLeitura(caminho, descricao) {
  const imagem = document.createElement("img");
  imagem.src = caminho;
  imagem.alt = descricao;
  const figura = document.createElement("figure");
  figura.append(imagem);
  return figura;
}

function validarCatalogoPublico(catalogo) {
  const campos = ["id", "question_id", "data", "prova"];
  if (!catalogo || typeof catalogo !== "object" || Array.isArray(catalogo) ||
      !Array.isArray(catalogo.items) || catalogo.items.some((item) =>
        !item || typeof item !== "object" || Array.isArray(item) ||
        campos.some((campo) => typeof item[campo] !== "string" || !item[campo].trim()) ||
        (item.aliases != null && (
          !Array.isArray(item.aliases) ||
          item.aliases.some((alias) => typeof alias !== "string" || !alias.trim())
        ))
      )) {
    throw new Error("Catálogo público incompatível");
  }
  const identidades = new Set();
  for (const item of catalogo.items) {
    // Both fields address the same lookup namespace; overlap is safe only
    // within one row, never between different questions.
    for (const identidade of new Set([item.id, item.question_id])) {
      if (identidades.has(identidade)) throw new Error("Catálogo público ambíguo");
      identidades.add(identidade);
    }
  }
  return catalogo;
}

function validarQuestaoPublica(dados, idEsperado) {
  if (!dados || typeof dados !== "object" || Array.isArray(dados) ||
      typeof idEsperado !== "string" || !idEsperado || dados.question_id !== idEsperado ||
      !Array.isArray(dados.blocks) || !Array.isArray(dados.options) ||
      dados.blocks.some((bloco) => !bloco || typeof bloco !== "object" || Array.isArray(bloco) ||
        (bloco.text != null && typeof bloco.text !== "string")) ||
      dados.options.length !== 5 ||
      dados.options.some((opcao, indice) => opcao?.label !== "ABCDE"[indice] ||
        typeof opcao.text !== "string" || !opcao.text.trim())) {
    throw new Error("Questão pública incompatível com o catálogo");
  }
  const privados = new Set([
    "answer_key", "correct_answer", "correct_option", "didactic_solution",
    "gabarito", "official_answer", "resolution", "solution",
  ]);
  function conferirPrivacidade(valor) {
    if (!valor || typeof valor !== "object") return;
    for (const [campo, conteudo] of Object.entries(valor)) {
      if (privados.has(campo.toLowerCase())) {
        throw new Error("Campo privado no enunciado público");
      }
      conferirPrivacidade(conteudo);
    }
  }
  conferirPrivacidade(dados);
  return dados;
}

async function questaoParaLeitura(item) {
  const cartao = elementoDeLeitura("article", "", "page-question");
  const titulo = elementoDeLeitura("h3", "Questão " + item.numero_oficial);
  if (item.anulada) titulo.append(elementoDeLeitura("span", "Anulada pelo INEP", "badge"));
  cartao.append(titulo);
  const imagens = elementoDeLeitura("details", "", "page-images");
  imagens.append(elementoDeLeitura("summary", "Imagens oficiais da questão " + item.numero_oficial));
  if (item.imagem_texto) imagens.append(imagemDeLeitura(item.imagem_texto, item.alt_texto || "Texto-base da questão"));
  imagens.append(imagemDeLeitura(item.imagem, item.alt || "Imagem oficial da questão " + item.numero_oficial));
  const link = elementoDeLeitura("a", "Abrir questão " + item.numero_oficial);
  link.href = "questao.html?" + new URLSearchParams({ id: item.id });

  try {
    const resposta = await fetch(item.data, { cache: "no-store" });
    if (!resposta.ok) throw new Error("Questão indisponível");
    const dados = validarQuestaoPublica(await resposta.json(), item.question_id);
    const idioma = item.occurrence?.idioma;
    for (const bloco of dados.blocks || []) {
      const texto = bloco.text?.replace(/^QUESTÃO \d+\s*(?:\r?\n|$)/i, "").trim();
      if (!texto) continue;
      const paragrafo = elementoDeLeitura("p", texto, "page-description");
      if (idioma) paragrafo.lang = idioma;
      cartao.append(paragrafo);
    }
    cartao.append(imagens);
    const alternativas = document.createElement("fieldset");
    alternativas.append(elementoDeLeitura("legend", "Alternativas da questão " + item.numero_oficial));
    const anterior = selecaoDaLeitura(item.question_id);
    const estado = elementoDeLeitura("p", "", "meta page-draft-status");
    estado.setAttribute("role", "status");
    for (const opcao of dados.options || []) {
      const rotulo = elementoDeLeitura("label", "", "option");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "leitura-" + item.question_id;
      radio.value = opcao.label;
      radio.checked = opcao.label === anterior;
      radio.addEventListener("change", () => {
        estado.textContent = guardarSelecaoDaLeitura(item.question_id, radio.value)
          ? "Rascunho guardado neste navegador." : "Não foi possível guardar o rascunho neste navegador.";
      });
      const identificador = elementoDeLeitura("span", opcao.label + " — ");
      const texto = elementoDeLeitura("span", opcao.text);
      const descricao = document.createElement("span");
      descricao.append(identificador, texto);
      rotulo.append(radio, descricao);
      alternativas.append(rotulo);
    }
    cartao.append(alternativas, estado);
  } catch (_) {
    cartao.append(imagens, elementoDeLeitura("p", "Não foi possível carregar o texto e as alternativas."));
  }
  cartao.append(link);
  return cartao;
}

async function abrirLeituraPagina(questoes) {
  const primeira = questoes[0];
  document.title = "Sistema ENEM — Página " + primeira.pagina + " (" + primeira.ano + ")";
  document.getElementById("card").hidden = true;
  document.getElementById("fonte").hidden = true;
  const shell = document.getElementById("page-shell");
  shell.closest("main").classList.add("modo-pagina");
  shell.hidden = false;
  document.getElementById("page-title").textContent = "Página " + primeira.pagina;
  document.getElementById("page-source").textContent = primeira.prova + " · " + primeira.fonte;

  const viewport = document.getElementById("page-viewport");
  const lista = document.getElementById("page-questions");
  const modo = document.getElementById("page-reading-mode");
  const status = document.getElementById("page-status");
  const reduzir = document.getElementById("page-zoom-minus");
  const ajustar = document.getElementById("page-zoom-fit");
  const ampliar = document.getElementById("page-zoom-plus");
  const compacta = window.matchMedia("(max-width: 600px)");
  let escolhaManual = false;
  let leitura = compacta.matches;
  let largura = 100;

  function atualizarZoom() {
    lista.style.setProperty("--page-width", largura + "%");
    reduzir.disabled = leitura || largura === 80;
    ajustar.disabled = leitura;
    ampliar.disabled = leitura || largura === 180;
    status.textContent = leitura ? "Leitura em uma coluna" : "Zoom da página: " + largura + "%";
  }

  function selecionarModo(ativo) {
    leitura = ativo;
    viewport.classList.toggle("read-mode", leitura);
    modo.textContent = leitura ? "Ver página inteira" : "Ler questões";
    modo.setAttribute("aria-pressed", String(leitura));
    for (const imagens of lista.querySelectorAll(".page-images")) imagens.open = !leitura;
    atualizarZoom();
  }

  modo.addEventListener("click", () => {
    escolhaManual = true;
    selecionarModo(!leitura);
  });
  compacta.addEventListener("change", evento => {
    if (!escolhaManual) selecionarModo(evento.matches);
  });
  reduzir.addEventListener("click", () => { largura -= 20; atualizarZoom(); });
  ajustar.addEventListener("click", () => { largura = 100; viewport.scrollLeft = 0; atualizarZoom(); });
  ampliar.addEventListener("click", () => { largura += 20; atualizarZoom(); });
  selecionarModo(leitura);

  lista.setAttribute("aria-busy", "true");
  lista.textContent = "Carregando as questões…";
  const ordenadas = [...questoes].sort((a, b) => a.numero_oficial - b.numero_oficial);
  lista.replaceChildren(...await Promise.all(ordenadas.map(questaoParaLeitura)));
  lista.setAttribute("aria-busy", "false");
  selecionarModo(leitura);
}
