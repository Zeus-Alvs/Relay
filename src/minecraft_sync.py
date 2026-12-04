import errno
import json
import logging
import os
import shutil
import threading
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

SENTINELA_RELAY = ".relay_perfil_ativo"
BACKUP_SUFIXO = "_backup_relay_pessoal"
_SWAP_LOCK = threading.Lock()


def obter_pasta_minecraft_padrao() -> str:
    """Detecta automaticamente o caminho padrão %APPDATA%\\.minecraft no Windows."""
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, ".minecraft")


def _caminho_user_settings(base_dir: str) -> str:
    return os.path.join(base_dir, "config", "user_settings.json")


def _caminho_estado_swap(base_dir: str) -> str:
    return os.path.join(base_dir, "perfis", ".swap_ativo.json")


def obter_pasta_minecraft(base_dir: str) -> str:
    """Retorna a pasta .minecraft configurada pelo usuário ou o caminho padrão."""
    cfg_path = _caminho_user_settings(base_dir)
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            custom_dir = (data.get("minecraft_dir") or "").strip()
            if custom_dir:
                return custom_dir
        except Exception as e:
            logger.warning(f"Falha ao ler user_settings.json: {e}")
    return obter_pasta_minecraft_padrao()


def salvar_pasta_minecraft(base_dir: str, caminho: str) -> Tuple[bool, str]:
    """Salva uma pasta .minecraft customizada em config/user_settings.json."""
    caminho_limpo = os.path.normpath((caminho or "").strip())
    if not caminho_limpo:
        return False, "Caminho inválido."

    cfg_path = _caminho_user_settings(base_dir)
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)

    dados: Dict = {}
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                dados = json.load(f) or {}
        except Exception:
            dados = {}

    dados["minecraft_dir"] = caminho_limpo
    try:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(dados, f, indent=2, ensure_ascii=False)
        return True, caminho_limpo
    except OSError as e:
        logger.error(f"Erro ao salvar pasta .minecraft: {e}")
        return False, f"Erro ao salvar configuração: {e}"


def obter_pastas_perfil(base_dir: str, codigo_servidor: str) -> Tuple[str, str]:
    """Retorna (pasta_mods, pasta_resourcepacks) isoladas para o servidor."""
    raiz_perfil = os.path.join(base_dir, "perfis", codigo_servidor)
    pasta_mods = os.path.join(raiz_perfil, "mods")
    pasta_packs = os.path.join(raiz_perfil, "resourcepacks")
    os.makedirs(pasta_mods, exist_ok=True)
    os.makedirs(pasta_packs, exist_ok=True)
    return pasta_mods, pasta_packs


def _mover_pasta_seguro(origem: str, destino: str) -> None:
    """
    Move uma pasta preferindo os.rename (atômico no mesmo drive) e usando
    shutil.move apenas quando origem e destino estão em unidades de disco diferentes.
    """
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    try:
        os.rename(origem, destino)
    except OSError as e:
        # EXDEV (18 no POSIX / WinError 17 no Windows) indica movimentação entre drives distintos
        winerr = getattr(e, "winerror", None)
        if e.errno == errno.EXDEV or winerr == 17:
            shutil.move(origem, destino)
        else:
            raise


def _eh_pasta_do_relay(pasta: str) -> bool:
    return os.path.isfile(os.path.join(pasta, SENTINELA_RELAY))


def _escrever_sentinela(pasta: str, codigo_servidor: str) -> None:
    os.makedirs(pasta, exist_ok=True)
    with open(os.path.join(pasta, SENTINELA_RELAY), "w", encoding="utf-8") as f:
        f.write(codigo_servidor)


def _remover_sentinela(pasta: str) -> None:
    caminho = os.path.join(pasta, SENTINELA_RELAY)
    if os.path.isfile(caminho):
        try:
            os.remove(caminho)
        except OSError:
            pass


def _pasta_tem_arquivos_reais(pasta: str) -> bool:
    if not os.path.isdir(pasta):
        return False
    for nome in os.listdir(pasta):
        if nome != SENTINELA_RELAY:
            return True
    return False


def _ler_estado_swap(base_dir: str) -> Optional[Dict]:
    caminho = _caminho_estado_swap(base_dir)
    if not os.path.isfile(caminho):
        return None
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _salvar_estado_swap(base_dir: str, estado: Dict) -> None:
    caminho = _caminho_estado_swap(base_dir)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(estado, f, indent=2, ensure_ascii=False)


def _limpar_estado_swap(base_dir: str) -> None:
    caminho = _caminho_estado_swap(base_dir)
    if os.path.isfile(caminho):
        try:
            os.remove(caminho)
        except OSError:
            pass


def _ativar_subpasta(
    minecraft_dir: str,
    nome_subpasta: str,
    pasta_perfil_origem: str,
    codigo_servidor: str,
) -> bool:
    """
    Faz o swap seguro de uma subpasta ('mods' ou 'resourcepacks'):
    1. Se já existir pasta pessoal na .minecraft (sem sentinela do Relay),
       renomeia para <nome>_backup_relay_pessoal usando os.rename.
    2. Move a pasta do perfil do servidor para a .minecraft.
    """
    destino_mc = os.path.join(minecraft_dir, nome_subpasta)
    backup_mc = os.path.join(minecraft_dir, f"{nome_subpasta}{BACKUP_SUFIXO}")

    if not os.path.isdir(pasta_perfil_origem):
        os.makedirs(pasta_perfil_origem, exist_ok=True)

    # Faz backup da pasta pessoal caso exista e não seja do Relay
    if os.path.exists(destino_mc):
        if _eh_pasta_do_relay(destino_mc):
            # Já está ativa (ex: mesma sessão); não sobrescreve backup pessoal
            logger.info(f"Subpasta '{nome_subpasta}' já pertence ao Relay.")
            return True
        if os.path.exists(backup_mc):
            raise RuntimeError(
                f"Backup pessoal já existe em '{backup_mc}'. Restaure antes de ativar novo perfil."
            )
        os.rename(destino_mc, backup_mc)
        logger.info(f"Backup pessoal criado: {destino_mc} -> {backup_mc}")

    _escrever_sentinela(pasta_perfil_origem, codigo_servidor)
    _mover_pasta_seguro(pasta_perfil_origem, destino_mc)
    logger.info(f"Perfil '{codigo_servidor}' ativado em {destino_mc}")
    return True


def _restaurar_subpasta(
    minecraft_dir: str,
    nome_subpasta: str,
    pasta_perfil_destino: str,
) -> None:
    """
    Devolve a subpasta do servidor da .minecraft para perfis/<CODIGO>/<nome>
    e restaura <nome>_backup_relay_pessoal para <nome> com os.rename.
    """
    origem_mc = os.path.join(minecraft_dir, nome_subpasta)
    backup_mc = os.path.join(minecraft_dir, f"{nome_subpasta}{BACKUP_SUFIXO}")

    if os.path.exists(origem_mc) and _eh_pasta_do_relay(origem_mc):
        _remover_sentinela(origem_mc)
        if os.path.exists(pasta_perfil_destino):
            # Se pasta de destino foi recriada vazia, remove para permitir os.rename limpo
            if not _pasta_tem_arquivos_reais(pasta_perfil_destino):
                shutil.rmtree(pasta_perfil_destino, ignore_errors=True)
            else:
                # Mescla arquivos para não perder nada
                for item in os.listdir(origem_mc):
                    src_item = os.path.join(origem_mc, item)
                    dst_item = os.path.join(pasta_perfil_destino, item)
                    if os.path.exists(dst_item):
                        if os.path.isdir(dst_item):
                            shutil.rmtree(dst_item, ignore_errors=True)
                        else:
                            os.remove(dst_item)
                    shutil.move(src_item, dst_item)
                shutil.rmtree(origem_mc, ignore_errors=True)
                origem_mc = ""
        if origem_mc and os.path.exists(origem_mc):
            _mover_pasta_seguro(origem_mc, pasta_perfil_destino)
            logger.info(f"Pasta do perfil devolvida: {origem_mc} -> {pasta_perfil_destino}")

    if os.path.exists(backup_mc):
        if not os.path.exists(os.path.join(minecraft_dir, nome_subpasta)):
            os.rename(backup_mc, os.path.join(minecraft_dir, nome_subpasta))
            logger.info(f"Backup pessoal restaurado: {backup_mc}")
        else:
            logger.warning(
                f"Não foi possível restaurar '{backup_mc}' pois '{nome_subpasta}' ainda existe."
            )


def ativar_perfil_servidor(
    base_dir: str,
    codigo_servidor: str,
    minecraft_dir: Optional[str] = None,
    incluir_resourcepacks: Optional[bool] = None,
) -> Tuple[bool, str]:
    """
    Ativa o perfil isolado de um servidor na pasta .minecraft via swap seguro.
    Se outro servidor estiver ativo, restaura-o primeiro.
    """
    with _SWAP_LOCK:
        mc_dir = minecraft_dir or obter_pasta_minecraft(base_dir)
        os.makedirs(mc_dir, exist_ok=True)

        estado_anterior = _ler_estado_swap(base_dir)
        if estado_anterior:
            if (
                estado_anterior.get("codigo") == codigo_servidor
                and os.path.normcase(estado_anterior.get("minecraft_dir", ""))
                == os.path.normcase(mc_dir)
            ):
                return True, f"Perfil {codigo_servidor} já está ativo na .minecraft."
            # Restaura perfil anterior antes de trocar
            _restaurar_perfil_interno(base_dir, estado_anterior)

        pasta_mods, pasta_packs = obter_pastas_perfil(base_dir, codigo_servidor)
        ativar_mods = _pasta_tem_arquivos_reais(pasta_mods)
        if incluir_resourcepacks is None:
            ativar_packs = _pasta_tem_arquivos_reais(pasta_packs)
        else:
            ativar_packs = incluir_resourcepacks and _pasta_tem_arquivos_reais(pasta_packs)

        if not ativar_mods and not ativar_packs:
            return True, "Servidor sem mods/texturas locais para aplicar na .minecraft."

        mods_swapped = False
        packs_swapped = False
        try:
            if ativar_mods:
                mods_swapped = _ativar_subpasta(mc_dir, "mods", pasta_mods, codigo_servidor)
            if ativar_packs:
                packs_swapped = _ativar_subpasta(
                    mc_dir, "resourcepacks", pasta_packs, codigo_servidor
                )

            _salvar_estado_swap(
                base_dir,
                {
                    "codigo": codigo_servidor,
                    "minecraft_dir": mc_dir,
                    "mods_swapped": mods_swapped,
                    "resourcepacks_swapped": packs_swapped,
                },
            )
            return True, f"Perfil de mods do servidor {codigo_servidor} ativado na .minecraft."
        except Exception as e:
            logger.error(f"Erro ao ativar perfil na .minecraft: {e}")
            # Rollback parcial em caso de erro
            if mods_swapped:
                try:
                    _restaurar_subpasta(mc_dir, "mods", pasta_mods)
                except Exception:
                    pass
            if packs_swapped:
                try:
                    _restaurar_subpasta(mc_dir, "resourcepacks", pasta_packs)
                except Exception:
                    pass
            return False, f"Erro no isolamento da .minecraft: {e}"


def _restaurar_perfil_interno(base_dir: str, estado: Dict) -> Tuple[bool, str]:
    codigo = estado.get("codigo", "")
    mc_dir = estado.get("minecraft_dir") or obter_pasta_minecraft(base_dir)
    if not codigo or not mc_dir:
        _limpar_estado_swap(base_dir)
        return True, "Nenhum perfil ativo para restaurar."

    raiz_perfil = os.path.join(base_dir, "perfis", codigo)
    pasta_mods = os.path.join(raiz_perfil, "mods")
    pasta_packs = os.path.join(raiz_perfil, "resourcepacks")
    os.makedirs(raiz_perfil, exist_ok=True)

    erros = []
    if estado.get("mods_swapped"):
        try:
            _restaurar_subpasta(mc_dir, "mods", pasta_mods)
        except Exception as e:
            logger.error(f"Erro ao restaurar mods: {e}")
            erros.append(str(e))

    if estado.get("resourcepacks_swapped"):
        try:
            _restaurar_subpasta(mc_dir, "resourcepacks", pasta_packs)
        except Exception as e:
            logger.error(f"Erro ao restaurar resourcepacks: {e}")
            erros.append(str(e))

    if not erros:
        _limpar_estado_swap(base_dir)
        return True, "Pasta .minecraft restaurada com segurança."
    return False, f"Restauração parcial com erros: {'; '.join(erros)}"


def restaurar_perfil_original(base_dir: str) -> Tuple[bool, str]:
    """
    Restaura a .minecraft original do jogador, devolvendo o perfil do servidor
    para perfis/<CODIGO_SERVIDOR>/ e renomeando *_backup_relay_pessoal de volta.
    """
    with _SWAP_LOCK:
        estado = _ler_estado_swap(base_dir)
        if not estado:
            return True, "Nenhum swap ativo."
        return _restaurar_perfil_interno(base_dir, estado)
