import logging
import os
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Relay-Minecraft-Orchestrator/1.0"
}

MOTORES_SUPORTADOS = ("Vanilla", "Paper", "Fabric")

MOJANG_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
PAPER_FILL_V3_VERSIONS_URL = "https://fill.papermc.io/v3/projects/paper/versions"
PAPER_FILL_V3_LATEST_BUILD_URL = "https://fill.papermc.io/v3/projects/paper/versions/{versao}/builds/latest"
FABRIC_GAME_VERSIONS_URL = "https://meta.fabricmc.net/v2/versions/game"
FABRIC_LOADER_VERSIONS_URL = "https://meta.fabricmc.net/v2/versions/loader"
FABRIC_INSTALLER_VERSIONS_URL = "https://meta.fabricmc.net/v2/versions/installer"
FABRIC_SERVER_JAR_URL = (
    "https://meta.fabricmc.net/v2/versions/loader/{versao}/{loader}/{installer}/server/jar"
)

_cache_lock = threading.Lock()
_cache_versoes: Dict[str, List[str]] = {}


def _normalizar_motor(motor: str) -> str:
    m = (motor or "").strip().lower()
    if m == "vanilla":
        return "Vanilla"
    if m == "paper":
        return "Paper"
    if m == "fabric":
        return "Fabric"
    raise ValueError(f"Motor não suportado: '{motor}'. Use Vanilla, Paper ou Fabric.")


def parse_motor_versao(motor_versao: str) -> Tuple[str, str]:
    """
    Separa uma string no formato '{Motor}-{Versao}' (ex: 'Fabric-26.1.2', 'Paper-1.21.4')
    em (motor_normalizado, versao).
    """
    texto = (motor_versao or "").strip()
    if not texto:
        raise ValueError("Identificador de motor/versão vazio.")

    if "-" in texto:
        parte_motor, parte_versao = texto.split("-", 1)
    elif " " in texto:
        parte_motor, parte_versao = texto.split(" ", 1)
    else:
        raise ValueError(f"Formato inválido '{texto}'. Esperado '{{Motor}}-{{Versao}}'.")

    motor = _normalizar_motor(parte_motor)
    versao = parte_versao.strip()
    if not versao:
        raise ValueError(f"Versão ausente em '{texto}'.")
    return motor, versao


def listar_versoes(motor: str, forcar_atualizacao: bool = False) -> List[str]:
    """
    Consulta as versões estáveis (releases) de Vanilla, Paper (Fill v3) ou Fabric,
    da mais recente para a mais antiga, com cache simples em memória durante a sessão.
    """
    motor_norm = _normalizar_motor(motor)

    if not forcar_atualizacao:
        with _cache_lock:
            if motor_norm in _cache_versoes:
                return list(_cache_versoes[motor_norm])

    versoes: List[str] = []

    if motor_norm == "Vanilla":
        resp = requests.get(MOJANG_MANIFEST_URL, headers=HEADERS, timeout=15.0)
        resp.raise_for_status()
        data = resp.json() or {}
        versoes = [
            v["id"]
            for v in (data.get("versions") or [])
            if isinstance(v, dict) and v.get("type") == "release" and v.get("id")
        ]

    elif motor_norm == "Paper":
        resp = requests.get(PAPER_FILL_V3_VERSIONS_URL, headers=HEADERS, timeout=15.0)
        resp.raise_for_status()
        data = resp.json()
        # Fill v3 retorna {"versions": [{"version": {"id": "..."}}, ...]} ou lista direta
        itens = data.get("versions", []) if isinstance(data, dict) else (data or [])
        for entry in itens:
            if isinstance(entry, dict):
                v_obj = entry.get("version")
                if isinstance(v_obj, dict) and v_obj.get("id"):
                    versoes.append(str(v_obj["id"]))
                elif entry.get("id"):
                    versoes.append(str(entry["id"]))
            elif isinstance(entry, str):
                versoes.append(entry)

    elif motor_norm == "Fabric":
        resp = requests.get(FABRIC_GAME_VERSIONS_URL, headers=HEADERS, timeout=15.0)
        resp.raise_for_status()
        data = resp.json() or []
        versoes = [
            v["version"]
            for v in data
            if isinstance(v, dict) and v.get("stable") is True and v.get("version")
        ]

    with _cache_lock:
        _cache_versoes[motor_norm] = list(versoes)

    return versoes


def _obter_url_download_vanilla(versao: str) -> str:
    resp_manifest = requests.get(MOJANG_MANIFEST_URL, headers=HEADERS, timeout=15.0)
    resp_manifest.raise_for_status()
    manifest = resp_manifest.json() or {}

    url_versao = ""
    for item in manifest.get("versions") or []:
        if item.get("id") == versao:
            url_versao = item.get("url", "")
            break

    if not url_versao:
        raise ValueError(f"Versão Vanilla '{versao}' não encontrada no manifesto da Mojang.")

    resp_ver = requests.get(url_versao, headers=HEADERS, timeout=15.0)
    resp_ver.raise_for_status()
    ver_data = resp_ver.json() or {}

    url_server = ((ver_data.get("downloads") or {}).get("server") or {}).get("url", "")
    if not url_server:
        raise ValueError(f"Download do server.jar indisponível para Vanilla '{versao}'.")
    return url_server


def _obter_url_download_paper(versao: str) -> str:
    url_latest = PAPER_FILL_V3_LATEST_BUILD_URL.format(versao=versao)
    resp = requests.get(url_latest, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    build_data = resp.json() or {}

    downloads = build_data.get("downloads") or {}
    server_dl = downloads.get("server:default") or {}
    url_jar = server_dl.get("url", "")
    if not url_jar:
        raise ValueError(f"URL de download 'server:default' não encontrada no Paper Fill v3 para '{versao}'.")
    return url_jar


def _obter_url_download_fabric(versao: str) -> str:
    resp_loader = requests.get(FABRIC_LOADER_VERSIONS_URL, headers=HEADERS, timeout=15.0)
    resp_loader.raise_for_status()
    loaders = resp_loader.json() or []
    loader_ver = ""
    for item in loaders:
        if isinstance(item, dict) and item.get("stable") is True and item.get("version"):
            loader_ver = item["version"]
            break
    if not loader_ver and loaders and isinstance(loaders[0], dict):
        loader_ver = loaders[0].get("version", "")

    resp_inst = requests.get(FABRIC_INSTALLER_VERSIONS_URL, headers=HEADERS, timeout=15.0)
    resp_inst.raise_for_status()
    installers = resp_inst.json() or []
    inst_ver = ""
    for item in installers:
        if isinstance(item, dict) and item.get("stable") is True and item.get("version"):
            inst_ver = item["version"]
            break
    if not inst_ver and installers and isinstance(installers[0], dict):
        inst_ver = installers[0].get("version", "")

    if not loader_ver or not inst_ver:
        raise ValueError("Não foi possível obter versões estáveis do Fabric loader/installer.")

    return FABRIC_SERVER_JAR_URL.format(versao=versao, loader=loader_ver, installer=inst_ver)


def _baixar_arquivo_atomico(
    url: str,
    destino_final: Path,
    callback_progresso: Optional[Callable[[int, int], None]] = None,
) -> Path:
    """Baixa com stream=True para server.jar.tmp e renomeia atomicamente para server.jar."""
    destino_final.parent.mkdir(parents=True, exist_ok=True)
    destino_tmp = destino_final.with_name(destino_final.name + ".tmp")

    try:
        with requests.get(url, headers=HEADERS, stream=True, timeout=60.0) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or 0)
            baixado = 0

            with open(destino_tmp, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    f.write(chunk)
                    baixado += len(chunk)
                    if callback_progresso:
                        callback_progresso(baixado, total)

        os.replace(destino_tmp, destino_final)
        return destino_final
    except Exception:
        if destino_tmp.exists():
            try:
                destino_tmp.unlink()
            except OSError:
                pass
        raise


def garantir_motor(
    motor_versao: str,
    pasta_motores: str,
    callback_progresso: Optional[Callable[[int, int], None]] = None,
) -> str:
    """
    Garante que o server.jar do motor/versão esteja disponível em
    {pasta_motores}/{Motor}-{Versao}/server.jar.
    - Se já existir localmente, retorna imediatamente sem baixar nada.
    - Caso contrário, baixa da API oficial para server.jar.tmp e renomeia para server.jar.
    """
    raiz = Path(pasta_motores)
    # Compatibilidade direta com pasta já baixada manualmente com o nome exato salvo no Firebase
    caminho_direto = raiz / motor_versao / "server.jar"
    if caminho_direto.is_file() and caminho_direto.stat().st_size > 0:
        return str(caminho_direto)

    motor, versao = parse_motor_versao(motor_versao)
    pasta_destino = raiz / f"{motor}-{versao}"
    caminho_jar = pasta_destino / "server.jar"
    if caminho_jar.is_file() and caminho_jar.stat().st_size > 0:
        return str(caminho_jar)

    logger.info(f"Baixando motor {motor}-{versao} sob demanda...")
    if motor == "Vanilla":
        url_download = _obter_url_download_vanilla(versao)
    elif motor == "Paper":
        url_download = _obter_url_download_paper(versao)
    elif motor == "Fabric":
        url_download = _obter_url_download_fabric(versao)
    else:
        raise ValueError(f"Motor não suportado: {motor}")

    _baixar_arquivo_atomico(url_download, caminho_jar, callback_progresso=callback_progresso)
    logger.info(f"Motor {motor}-{versao} salvo em {caminho_jar}")
    return str(caminho_jar)


def garantir_eula(server_dir: str) -> str:
    """
    Garante que eula.txt exista na pasta de execução do servidor com eula=true,
    evitando que o Minecraft feche sozinho na primeira inicialização.
    """
    pasta = Path(server_dir)
    pasta.mkdir(parents=True, exist_ok=True)
    eula_path = pasta / "eula.txt"

    if eula_path.is_file():
        try:
            conteudo = eula_path.read_text(encoding="utf-8", errors="replace")
            for linha in conteudo.splitlines():
                if linha.strip().lower() == "eula=true":
                    return str(eula_path)
        except OSError:
            pass

    eula_path.write_text("# Aceito automaticamente pelo Relay\neula=true\n", encoding="utf-8")
    logger.info(f"eula.txt configurado com eula=true em {eula_path}")
    return str(eula_path)
