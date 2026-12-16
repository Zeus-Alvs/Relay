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


def _parse_motor_e_versao(motor_versao: str) -> Tuple[str, str]:
    texto = str(motor_versao or "").strip()
    if "-" in texto:
        m, v = texto.split("-", 1)
        return m.strip().lower(), v.strip()
    return texto.lower(), ""


def _parse_mc_version_tuple(ver: str) -> Tuple[int, ...]:
    nums = [int(p) for p in re.findall(r"\d+", str(ver or ""))]
    return tuple(nums)


def _eh_motor_paper_like(motor: str) -> bool:
    return (motor or "").strip().lower() in ("paper", "spigot", "purpur", "bukkit", "folia")


def avaliar_risco_troca_motor(
    versao_atual: str,
    versao_nova: str,
    qtd_mods_manifesto: int = 0,
    max_backups: int = 5,
) -> Dict:
    """
    Avalia compatibilidade e riscos da troca de motor/versão.
    Retorna dict com:
      - nivel: "mesmo" | "seguro" | "aviso" | "perigo"
      - precisa_converter_paper: bool (Paper -> Vanilla/Fabric)
      - avisos: List[str]
      - resumo: str
    """
    m_atual, v_atual = _parse_motor_e_versao(versao_atual)
    m_novo, v_novo = _parse_motor_e_versao(versao_nova)

    if m_atual == m_novo and v_atual == v_novo:
        return {
            "nivel": "mesmo",
            "precisa_converter_paper": False,
            "avisos": ["O servidor já está usando exatamente este motor e versão."],
            "resumo": "Nenhuma alteração necessária.",
        }

    avisos = []
    nivel = "seguro"
    precisa_converter_paper = False

    paper_atual = _eh_motor_paper_like(m_atual)
    paper_novo = _eh_motor_paper_like(m_novo)

    # 1. Análise de mudança de motor
    if m_atual == "fabric" and m_novo in ("vanilla", "paper"):
        nivel = "aviso"
        extra_mods = f" ({qtd_mods_manifesto} item(ns) no manifesto)" if qtd_mods_manifesto > 0 else ""
        avisos.append(
            f"Atenção (perda potencial de conteúdo): saindo do Fabric para {m_novo.capitalize()}{extra_mods}, "
            "blocos, itens, biomas ou entidades adicionados por mods podem desaparecer ao abrir o mundo."
        )
        avisos.append(
            f"Proteção automática: um backup completo (mundo + motor {versao_atual} + lista de mods) "
            f"será criado agora e ficará salvo na janela de Backups (até os {max_backups} backups mais "
            "recentes deste mundo) caso você se arrependa e queira restaurar tudo exatamente como estava."
        )
    elif paper_atual and not paper_novo:
        precisa_converter_paper = True
        nivel = "aviso"
        avisos.append(
            f"Conversão automática de dimensões: o Relay moverá world_nether/DIM-1 e world_the_end/DIM1 "
            f"de volta para dentro de world/ para preservar o Nether e o The End no {m_novo.capitalize()}."
        )
        if qtd_mods_manifesto > 0:
            avisos.append(
                f"Plugins Paper no manifesto ({qtd_mods_manifesto} item(ns)) não serão carregados no {m_novo.capitalize()}."
            )
        avisos.append(
            f"Um backup completo automático (incluindo o motor {versao_atual}) será salvo antes da conversão "
            f"(disponível por até os {max_backups} backups mais recentes deste mundo)."
        )
    elif not paper_atual and paper_novo:
        avisos.append(
            "O Paper separará automaticamente o Nether e o The End em world_nether/ e world_the_end/ na primeira inicialização, sem perda de progresso."
        )
        avisos.append(
            f"Backup completo automático (com motor {versao_atual}) será criado antes da troca."
        )
    elif m_atual == "vanilla" and m_novo == "fabric":
        avisos.append(
            "Migração 100% compatível: Vanilla e Fabric usam exatamente a mesma estrutura de pastas do mundo (Nether e The End preservados)."
        )
        avisos.append(
            f"Backup completo automático (com motor {versao_atual}) será criado antes da troca por segurança."
        )

    # 2. Análise de mudança de versão do Minecraft
    t_atual = _parse_mc_version_tuple(v_atual)
    t_novo = _parse_mc_version_tuple(v_novo)
    if t_atual and t_novo and t_atual != t_novo:
        if t_novo < t_atual:
            nivel = "perigo"
            avisos.insert(
                0,
                f"ALERTA CRÍTICO (Downgrade {v_atual} → {v_novo}): voltar para uma versão anterior do Minecraft "
                "pode corromper chunks, inventários e entidades! Só prossiga se tiver certeza — o backup automático "
                f"permitirá reverter para {versao_atual} (enquanto estiver entre os {max_backups} backups mais recentes)."
            )
        else:
            if nivel == "seguro":
                nivel = "aviso"
            avisos.append(
                f"Upgrade de versão ({v_atual} → {v_novo}): o Minecraft atualizará os chunks automaticamente "
                "na primeira inicialização. Se algum mod não for compatível, atualize os mods ou restaure o backup."
            )

    resumos = {
        "seguro": "Troca segura e compatível.",
        "aviso": "Troca possível com avisos importantes (backup automático garantido).",
        "perigo": "Troca com risco alto (downgrade de versão — backup automático obrigatório).",
    }
    return {
        "nivel": nivel,
        "precisa_converter_paper": precisa_converter_paper,
        "avisos": avisos,
        "resumo": resumos.get(nivel, ""),
    }


def converter_dimensoes_paper_para_vanilla(server_dir: str) -> Tuple[bool, str]:
    """
    Converte a estrutura de dimensões do Paper (world_nether/DIM-1 e world_the_end/DIM1)
    de volta para o formato Vanilla/Fabric (world/DIM-1 e world/DIM1) preservando todo o conteúdo.
    """
    world_dir = os.path.join(server_dir, "world")
    if not os.path.isdir(world_dir):
        return True, "Pasta world/ não encontrada localmente; nenhuma conversão necessária."

    mapeamento = (
        ("world_nether", "DIM-1"),
        ("world_the_end", "DIM1"),
    )
    convertidas = []
    try:
        for pasta_paper, sub_dim in mapeamento:
            caminho_paper = os.path.join(server_dir, pasta_paper)
            origem_dim = os.path.join(caminho_paper, sub_dim)
            if os.path.isdir(origem_dim):
                destino_dim = os.path.join(world_dir, sub_dim)
                if os.path.exists(destino_dim):
                    shutil.rmtree(destino_dim)
                shutil.copytree(origem_dim, destino_dim)
                shutil.rmtree(caminho_paper, ignore_errors=True)
                convertidas.append(f"{pasta_paper}/{sub_dim} -> world/{sub_dim}")
                logger.info(f"Dimensão convertida com segurança: {pasta_paper}/{sub_dim} -> world/{sub_dim}")
            elif os.path.isdir(caminho_paper):
                # Pasta vazia/residual sem DIM; remove para não poluir Vanilla/Fabric
                shutil.rmtree(caminho_paper, ignore_errors=True)

        if convertidas:
            return True, f"Dimensões convertidas: {', '.join(convertidas)}."
        return True, "Nenhuma dimensão separada do Paper encontrada para converter."
    except Exception as e:
        logger.error(f"Erro ao converter dimensões Paper -> Vanilla/Fabric: {e}")
        return False, f"Erro ao converter dimensões do Paper: {e}"
