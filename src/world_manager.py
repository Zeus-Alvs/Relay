import logging
import os
import re
import shutil
import unicodedata
from datetime import datetime
from typing import Dict, Iterable, Optional, Tuple

from auth_manager import rtdb_request

logger = logging.getLogger(__name__)

MUNDO_PADRAO_ID = "temporada_1"
PASTAS_MUNDO = ("world", "world_nether", "world_the_end")
ARQUIVO_MUNDO_LOCAL = ".mundo_local_ativo"

TIPOS_MUNDO_UI = [
    ("Padrão (default)", "default"),
    ("Plano (flat)", "flat"),
    ("Biomas Grandes (large_biomes)", "large_biomes"),
    ("Amplificado (amplified)", "amplified"),
]

LABEL_PARA_LEVEL_TYPE = {label: val for label, val in TIPOS_MUNDO_UI}
LEVEL_TYPE_PARA_LABEL = {val: label for label, val in TIPOS_MUNDO_UI}


def gerar_slug_mundo(nome: str, existentes: Optional[Iterable[str]] = None) -> str:
    """
    Gera um ID seguro (slug sem acentos, espaços ou caracteres proibidos pelo Firebase).
    Evita colisões adicionando sufixo _2, _3, ... caso já exista.
    """
    texto = (nome or "").strip()
    if not texto:
        texto = "temporada_1"

    normalizado = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", normalizado.lower()).strip("_")
    if not slug:
        slug = "mundo"

    existentes_set = set(existentes or [])
    if slug not in existentes_set:
        return slug

    indice = 2
    while f"{slug}_{indice}" in existentes_set:
        indice += 1
    return f"{slug}_{indice}"


def criar_registro_mundo_dict(
    nome: str = "Temporada 1",
    seed: str = "",
    level_type: str = "default",
    generate_structures: bool = True,
    hardcore: bool = False,
    inicializado: bool = False,
    criado_em: Optional[str] = None,
) -> Dict:
    """Monta o dicionário padrão de um mundo para salvar em /servidores/{codigo}/mundos/{id}."""
    tipo_norm = (level_type or "default").strip().lower()
    if tipo_norm not in LEVEL_TYPE_PARA_LABEL:
        tipo_norm = "default"
    return {
        "nome": (nome or "Temporada 1").strip() or "Temporada 1",
        "seed": (seed or "").strip(),
        "level_type": tipo_norm,
        "generate_structures": bool(generate_structures),
        "hardcore": bool(hardcore),
        "criado_em": criado_em if criado_em is not None else datetime.now().strftime("%Y-%m-%d %H:%M"),
        "inicializado": bool(inicializado),
    }


def _servidor_esta_ativo(db_url: str, codigo_servidor: str) -> Tuple[bool, str]:
    """Verifica no RTDB se o servidor está ONLINE ou INICIANDO."""
    try:
        resp = rtdb_request("GET", f"/servidores/{codigo_servidor}/cluster.json", db_url=db_url, timeout=5.0)
        cluster = resp.json() or {}
        if not isinstance(cluster, dict):
            return False, "OFFLINE"
        status = str(cluster.get("status") or "OFFLINE").upper()
        return status in ("ONLINE", "INICIANDO"), status
    except Exception:
        return False, "OFFLINE"


def obter_mundos_servidor(db_url: str, codigo_servidor: str) -> Tuple[str, Dict[str, Dict]]:
    """
    Retorna (mundo_ativo, mundos_dict) do servidor no Firebase.
    Fallback compatível: servidores antigos sem 'mundo_ativo' usam 'temporada_1'
    com inicializado=True.
    """
    try:
        resp_ativo = rtdb_request("GET", f"/servidores/{codigo_servidor}/mundo_ativo.json", db_url=db_url, timeout=5.0)
        mundo_ativo = resp_ativo.json()
        resp_mundos = rtdb_request("GET", f"/servidores/{codigo_servidor}/mundos.json", db_url=db_url, timeout=5.0)
        mundos = resp_mundos.json()
    except Exception as e:
        logger.error(f"Erro ao obter mundos do servidor {codigo_servidor}: {e}")
        mundo_ativo = None
        mundos = None

    if not isinstance(mundos, dict) or not mundos:
        mundo_ativo_id = str(mundo_ativo).strip() if mundo_ativo else MUNDO_PADRAO_ID
        fallback = {
            mundo_ativo_id: criar_registro_mundo_dict(
                nome="Temporada 1",
                seed="",
                level_type="default",
                generate_structures=True,
                hardcore=False,
                inicializado=True,
                criado_em="",
            )
        }
        return mundo_ativo_id, fallback

    mundo_ativo_id = str(mundo_ativo).strip() if mundo_ativo else ""
    if not mundo_ativo_id or mundo_ativo_id not in mundos:
        mundo_ativo_id = MUNDO_PADRAO_ID if MUNDO_PADRAO_ID in mundos else next(iter(mundos.keys()))

    return mundo_ativo_id, mundos


def criar_mundo_servidor(
    db_url: str,
    codigo_servidor: str,
    nome: str,
    seed: str = "",
    level_type: str = "default",
    generate_structures: bool = True,
    hardcore: bool = False,
    definir_como_ativo: bool = False,
) -> Tuple[bool, str, str]:
    """
    Cria um novo mundo em /servidores/{codigo}/mundos/{slug} com inicializado=False.
    Se definir_como_ativo=True, exige que o servidor esteja OFFLINE.
    Retorna (sucesso, world_id, mensagem).
    """
    nome_limpo = (nome or "").strip()
    if not nome_limpo:
        return False, "", "Informe um nome para o novo mundo."

    if definir_como_ativo:
        ativo, status = _servidor_esta_ativo(db_url, codigo_servidor)
        if ativo:
            return False, "", f"Não é possível ativar um novo mundo enquanto o servidor está {status}."

    _, mundos_existentes = obter_mundos_servidor(db_url, codigo_servidor)
    world_id = gerar_slug_mundo(nome_limpo, mundos_existentes.keys())
    dados_mundo = criar_registro_mundo_dict(
        nome=nome_limpo,
        seed=seed,
        level_type=level_type,
        generate_structures=generate_structures,
        hardcore=hardcore,
        inicializado=False,
    )

    try:
        req = rtdb_request(
            "PUT",
            f"/servidores/{codigo_servidor}/mundos/{world_id}.json",
            db_url=db_url,
            json=dados_mundo,
            timeout=8.0,
        )
        if req.status_code != 200:
            return False, "", f"Erro do Firebase ({req.status_code}) ao criar mundo."

        if definir_como_ativo:
            req_at = rtdb_request(
                "PUT",
                f"/servidores/{codigo_servidor}/mundo_ativo.json",
                db_url=db_url,
                json=world_id,
                timeout=8.0,
            )
            if req_at.status_code != 200:
                return True, world_id, f"Mundo '{nome_limpo}' criado, mas falhou ao ativar."
            return True, world_id, f"Mundo '{nome_limpo}' criado e definido como ativo!"

        return True, world_id, f"Mundo '{nome_limpo}' criado com sucesso!"
    except Exception as e:
        logger.error(f"Erro ao criar mundo '{nome_limpo}': {e}")
        return False, "", "Erro de rede ao criar o mundo."


def ativar_mundo_servidor(
    db_url: str,
    codigo_servidor: str,
    world_id: str,
) -> Tuple[bool, str]:
    """
    Altera o mundo_ativo do servidor no Firebase.
    Bloqueia a troca se o servidor estiver ONLINE ou INICIANDO.
    """
    ativo, status = _servidor_esta_ativo(db_url, codigo_servidor)
    if ativo:
        return False, f"O servidor precisa estar OFFLINE para trocar de mundo (estado atual: {status})."

    _, mundos = obter_mundos_servidor(db_url, codigo_servidor)
    if world_id not in mundos:
        return False, f"Mundo '{world_id}' não encontrado."

    try:
        req = rtdb_request(
            "PUT",
            f"/servidores/{codigo_servidor}/mundo_ativo.json",
            db_url=db_url,
            json=world_id,
            timeout=8.0,
        )
        if req.status_code == 200:
            nome = mundos[world_id].get("nome", world_id)
            return True, f"Mundo ativo alterado para '{nome}'."
        return False, f"Erro do Firebase ({req.status_code}) ao trocar de mundo."
    except Exception as e:
        logger.error(f"Erro ao ativar mundo '{world_id}': {e}")
        return False, "Erro de rede ao trocar de mundo."


def marcar_mundo_inicializado(db_url: str, codigo_servidor: str, world_id: str) -> bool:
    """Marca inicializado=True no RTDB após o servidor subir o mundo pela 1ª vez."""
    try:
        req = rtdb_request(
            "PATCH",
            f"/servidores/{codigo_servidor}/mundos/{world_id}.json",
            db_url=db_url,
            json={"inicializado": True},
            timeout=8.0,
        )
        return req.status_code == 200
    except Exception as e:
        logger.error(f"Erro ao marcar mundo '{world_id}' como inicializado: {e}")
        return False


def limpar_pastas_mundo_local(server_dir: str) -> int:
    """
    Remove world/, world_nether/ e world_the_end/ da pasta local de execução
    para evitar mistura de chunks ao gerar mundo novo ou trocar de temporada.
    """
    removidas = 0
    for nome_pasta in PASTAS_MUNDO:
        caminho = os.path.join(server_dir, nome_pasta)
        if os.path.exists(caminho):
            shutil.rmtree(caminho, ignore_errors=True)
            removidas += 1
            logger.info(f"Pasta de mundo local limpa: {caminho}")
    return removidas


def obter_mundo_local_marcado(server_dir: str) -> str:
    caminho = os.path.join(server_dir, ARQUIVO_MUNDO_LOCAL)
    if os.path.isfile(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return ""


def marcar_mundo_local(server_dir: str, codigo_servidor: str, world_id: str) -> None:
    os.makedirs(server_dir, exist_ok=True)
    caminho = os.path.join(server_dir, ARQUIVO_MUNDO_LOCAL)
    try:
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(f"{codigo_servidor}:{world_id}")
    except OSError:
        pass


def aplicar_config_geracao_properties(server_dir: str, mundo_cfg: Dict) -> str:
    """
    Injeta level-seed, level-type, generate-structures e hardcore no server.properties
    local preservando todas as demais propriedades existentes.
    """
    os.makedirs(server_dir, exist_ok=True)
    caminho = os.path.join(server_dir, "server.properties")

    atualizacoes = {
        "level-seed": str(mundo_cfg.get("seed") or "").strip(),
        "level-type": str(mundo_cfg.get("level_type") or "default").strip().lower(),
        "generate-structures": "true" if mundo_cfg.get("generate_structures", True) else "false",
        "hardcore": "true" if mundo_cfg.get("hardcore", False) else "false",
    }

    linhas_existentes = []
    if os.path.isfile(caminho):
        with open(caminho, "r", encoding="utf-8", errors="replace") as f:
            linhas_existentes = f.readlines()

    restantes = dict(atualizacoes)
    novas_linhas = []
    for linha in linhas_existentes:
        if "=" in linha and not linha.strip().startswith("#"):
            chave = linha.split("=", 1)[0].strip()
            if chave in restantes:
                novas_linhas.append(f"{chave}={restantes.pop(chave)}\n")
                continue
        novas_linhas.append(linha)

    for k, v in restantes.items():
        novas_linhas.append(f"{k}={v}\n")

    with open(caminho, "w", encoding="utf-8") as f:
        f.writelines(novas_linhas)

    logger.info(f"Configurações de geração aplicadas em {caminho}: {atualizacoes}")
    return caminho
