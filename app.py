# -*- coding: utf-8 -*-
"""
App Streamlit: baixa páginas a partir de um .txt com uma URL por linha
- Salva um arquivo por URL, nomeado pela posição (1.txt, 2.txt, ...).
- Modo Requests (rápido) OU Chromium/Playwright (renderiza JS).
- Funciona no Windows local e no Streamlit Community Cloud.
"""

# --- Fix do asyncio no Windows (evita NotImplementedError ao abrir subprocesso) ---
import sys, asyncio
if sys.platform.startswith("win"):
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass
# ----------------------------------------------------------------------------------

import io
import zipfile
import shutil
import subprocess
from typing import Dict, Optional

import requests
from bs4 import BeautifulSoup
import streamlit as st


st.set_page_config(page_title="Baixar conteúdo de URLs", page_icon="🌐", layout="centered")

st.title("🌐 Baixar conteúdo de páginas por lista de URLs")
st.write(
    "Envie um arquivo `.txt` com **uma URL por linha**. "
    "Para cada URL, vamos baixar o conteúdo e gerar um arquivo de texto "
    "nomeado pela **posição da linha** (ex.: `1.txt`, `2.txt`)."
)

uploaded = st.file_uploader("Selecione o arquivo .txt com as URLs", type=["txt"])

motor = st.radio(
    "Motor de captura",
    ["Requests (rápido)", "Chromium (renderiza JS)"],
    index=0,
    help="Requests é mais leve. Chromium executa JavaScript (útil para páginas dinâmicas)."
)

modo = st.radio(
    "O que salvar em cada arquivo?",
    ["HTML completo (tudo que a página retornar/renderizar)", "Texto extraído (sem HTML)"],
    index=0
)

timeout = st.number_input("Timeout por URL (segundos)", min_value=1, max_value=180, value=25)

# User-Agent de Chrome por padrão
user_agent = st.text_input(
    "User-Agent",
    value="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit(537.36) "
          "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

espera = None
if motor == "Chromium (renderiza JS)":
    espera = st.selectbox(
        "Quando considerar a página carregada?",
        ["networkidle", "load", "domcontentloaded"],
        index=0,
        help="networkidle costuma capturar SPAs melhor."
    )

st.caption("Obs.: linhas em branco serão ignoradas (sem criar arquivo). A numeração segue a posição no arquivo.")


@st.cache_resource(show_spinner=False)
def ensure_playwright_browser() -> bool:
    """
    Garante que o binário do Chromium do Playwright esteja instalado.
    Útil no Streamlit Cloud. Retorna True/False (sucesso/falha).
    """
    # Só tenta se o CLI existir
    cli = shutil.which("playwright")
    if not cli:
        return False
    try:
        # Evita logar no app; silencioso
        subprocess.run([cli, "install", "chromium"], check=False, capture_output=True)
        return True
    except Exception:
        return False


def baixar_via_requests(url: str, timeout_s: int, ua: str) -> str:
    resp = requests.get(
        url,
        headers={"User-Agent": ua},
        timeout=timeout_s,
        allow_redirects=True,
    )
    # Melhor esforço de encoding
    if not resp.encoding:
        try:
            resp.encoding = resp.apparent_encoding or "utf-8"
        except Exception:
            resp.encoding = "utf-8"
    return resp.text


def extrair_texto(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text(separator="\n", strip=True)


def baixar_via_chromium(idx_to_url: Dict[int, Optional[str]], timeout_s: int, ua: str, wait_until: str):
    """
    Retorna um dict {idx: html_ou_erro} usando um único browser/context.
    Executa JS e captura o DOM final.
    """
    # No Cloud, garantir o navegador (cacheado)
    ensure_playwright_browser()

    try:
        from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    except Exception as e:
        # Falta pacote/instalação
        return {idx: (None if not url else f"[ERRO PLAYWRIGHT - IMPORT]\nURL: {url}\nDetalhes: {repr(e)}\n")
                for idx, url in idx_to_url.items()}

    resultados = {}
    try:
        with sync_playwright() as p:
            # Flags comuns para ambiente restrito (Cloud/containers)
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"]
            )
            context = browser.new_context(user_agent=ua)
            page = context.new_page()

            for idx, url in idx_to_url.items():
                if not url:
                    resultados[idx] = None
                    continue
                try:
                    page.goto(url, timeout=timeout_s * 1000, wait_until=wait_until)
                    html = page.content()
                    resultados[idx] = html
                except PWTimeout as e:
                    resultados[idx] = f"[ERRO AO CARREGAR - TIMEOUT]\nURL: {url}\nDetalhes: {repr(e)}\n"
                except Exception as e:
                    resultados[idx] = f"[ERRO AO CARREGAR]\nURL: {url}\nDetalhes: {repr(e)}\n"

            context.close()
            browser.close()
    except Exception as e:
        # Falha geral (loop/policy/so libs, etc.)
        for idx, url in idx_to_url.items():
            if not url:
                resultados[idx] = None
            else:
                resultados[idx] = f"[ERRO PLAYWRIGHT]\nURL: {url}\nDetalhes: {repr(e)}\n"

    return resultados


if st.button("🚀 Processar"):
    if not uploaded:
        st.error("Envie um arquivo .txt com as URLs.")
        st.stop()

    try:
        content = uploaded.read().decode("utf-8", errors="ignore")
    except Exception as e:
        st.error(f"Não consegui ler o arquivo: {e!r}")
        st.stop()

    linhas = content.splitlines()
    total = len(linhas)
    if total == 0:
        st.warning("Seu arquivo está vazio.")
        st.stop()

    progresso = st.progress(0)
    buffer_zip = io.BytesIO()
    resultados_tabela = []

    # Mapa índice->URL (mantém numeração mesmo com linhas vazias)
    idx_to_url = {idx: raw.strip() for idx, raw in enumerate(linhas, start=1)}

    with zipfile.ZipFile(buffer_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if motor == "Chromium (renderiza JS)":
            htmls = baixar_via_chromium(idx_to_url, timeout, user_agent, espera)
            for idx in range(1, total + 1):
                url = idx_to_url[idx]
                filename = f"{idx}.txt"
                if not url:
                    progresso.progress(idx / total)
                    continue
                conteudo = htmls.get(idx, "")
                if conteudo is None:
                    progresso.progress(idx / total)
                    continue
                if modo.startswith("Texto extraído") and not str(conteudo).startswith("[ERRO"):
                    try:
                        conteudo = extrair_texto(conteudo)
                    except Exception as e:
                        conteudo = f"[ERRO AO EXTRAIR TEXTO]\nURL: {url}\nDetalhes: {repr(e)}\n"
                zf.writestr(filename, conteudo)
                resultados_tabela.append(
                    {"linha": idx, "url": url, "motor": "Chromium", "chars_salvos": len(conteudo)}
                )
                progresso.progress(idx / total)
        else:
            # Requests
            for idx in range(1, total + 1):
                url = idx_to_url[idx]
                filename = f"{idx}.txt"
                if not url:
                    progresso.progress(idx / total)
                    continue
                try:
                    html = baixar_via_requests(url, timeout, user_agent)
                    conteudo = extrair_texto(html) if modo.startswith("Texto extraído") else html
                except Exception as e:
                    conteudo = f"[ERRO AO BAIXAR]\nURL: {url}\nDetalhes: {repr(e)}\n"

                zf.writestr(filename, conteudo)
                resultados_tabela.append(
                    {"linha": idx, "url": url, "motor": "Requests", "chars_salvos": len(conteudo)}
                )
                progresso.progress(idx / total)

    buffer_zip.seek(0)
    urls_processadas = sum(1 for v in idx_to_url.values() if v)
    st.success(f"Concluído! {urls_processadas} URL(s) processada(s).")
    st.download_button(
        "⬇️ Baixar ZIP com os arquivos",
        data=buffer_zip,
        file_name="paginas.zip",
        mime="application/zip",
    )

    if resultados_tabela:
        st.write("### Resumo")
        st.dataframe(resultados_tabela, use_container_width=True)

st.markdown("---")
st.markdown(
    "⚠️ Respeite os termos de uso e o `robots.txt` dos sites.\n\n"
    "Chromium é indicado quando a página depende fortemente de JavaScript. "
    "Para páginas estáticas, `Requests` costuma ser mais rápido e estável."
)
