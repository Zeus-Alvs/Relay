import hashlib
import io
import json
import logging
import os
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Dict, List, Optional, Set, Tuple

import requests

logger = logging.getLogger(__name__)

MODRINTH_API_BASE = "https://api.modrinth.com/v2"
HEADERS = {
    "User-Agent": "Relay-Orchestrator/1.0 (https://github.com/relay-mc)"
}

LOADERS_CONHECIDOS = (
    "neoforge",
    "fabric",
    "quilt",
    "forge",
    "purpur",
    "paper",
    "spigot",
    "bukkit",
    "folia",
    "velocity",
    "bungeecord",
    "waterfall",
    "vanilla",
)

TIPO_UI_PARA_MODRINTH = {
    "Mods": "mod",
    "Plugins": "mod",
    "Modpacks": "modpack",
    "Texturas": "resourcepack",
    "mod": "mod",
    "plugin": "mod",
    "modpack": "modpack",
    "resourcepack": "resourcepack",
}


def tipos_permitidos_para_motor(loader: str) -> List[str]:
    """
    Retorna apenas os tipos de conteúdo compatíveis com o motor do servidor:
      - Vanilla: apenas Texturas
      - Paper: Plugins e Texturas
      - Fabric (e outros loaders de mods): Mods, Modpacks e Texturas
    """
    loader_norm = (loader or "").strip().lower()
    if loader_norm == "vanilla":
        return ["Texturas"]
    if loader_norm in ("paper", "spigot", "purpur", "bukkit", "folia"):
        return ["Plugins", "Texturas"]
    return ["Mods", "Modpacks", "Texturas"]


def parse_motor_info(versao_str: str) -> Tuple[str, str]:
    """
    Extrai (mc_version, loader) do campo 'versao' configurado no servidor.
    Exemplos:
        'Fabric 1.20.1' -> ('1.20.1', 'fabric')
        'forge-1.19.2'  -> ('1.19.2', 'forge')
        'Paper_1.21'    -> ('1.21', 'paper')
        '1.20.4'        -> ('1.20.4', '')
    """
    texto = (versao_str or "").strip()
    texto_lower = texto.lower()

    mc_version = ""
    match_ver = re.search(r"\b(\d+\.\d+(?:\.\d+)?)\b", texto)
    if match_ver:
        mc_version = match_ver.group(1)

    loader = ""
    for candidato in LOADERS_CONHECIDOS:
        if candidato in texto_lower:
            loader = candidato
            break

    return mc_version, loader


def sanitizar_chave_firebase(chave: str) -> str:
    """Remove caracteres proibidos pelo Firebase Realtime Database (. $ # [ ] /)."""
    return re.sub(r"[.$#\[\]/\s]+", "_", str(chave)).strip("_") or "item"


def _calcular_hash_arquivo(caminho: str, algoritmo: str = "sha1") -> str:
    h = hashlib.new(algoritmo)
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(65536), b""):
            h.update(bloco)
    return h.hexdigest().lower()


def _arquivo_valido_local(caminho: str, sha1: str = "", sha512: str = "") -> bool:
    """Verifica se o arquivo já existe localmente com o mesmo hash esperado."""
    if not os.path.isfile(caminho):
        return False
    try:
        if sha1:
            return _calcular_hash_arquivo(caminho, "sha1") == sha1.lower()
        if sha512:
            return _calcular_hash_arquivo(caminho, "sha512") == sha512.lower()
        # Sem hash informado no manifesto: considera existente se tiver tamanho > 0
        return os.path.getsize(caminho) > 0
    except OSError:
        return False


def buscar_modrinth_paginado(
    query: str,
    tipo: str = "Mods",
    mc_version: str = "",
    loader: str = "",
    limit: int = 25,
    offset: int = 0,
) -> Tuple[bool, List[Dict], int, str]:
    """
    Busca projetos na API Labrinth v2 do Modrinth com paginação real (limit/offset/total_hits),
    filtrando estritamente por tipo, versão do Minecraft e loader do servidor.
    """
    project_type = TIPO_UI_PARA_MODRINTH.get(tipo, "mod")
    loader_norm = (loader or "").strip().lower()

    if loader_norm == "vanilla" and project_type != "resourcepack":
        return True, [], 0, "Servidores Vanilla suportam apenas Texturas."

    facets: List[List[str]] = [[f"project_type:{project_type}"]]

    if mc_version:
        facets.append([f"versions:{mc_version.strip()}"])

    if loader_norm and loader_norm != "vanilla" and project_type in ("mod", "modpack"):
        facets.append([f"categories:{loader_norm}"])

    query_limpa = (query or "").strip()
    params = {
        "query": query_limpa,
        "facets": json.dumps(facets),
        "limit": max(1, min(100, int(limit))),
        "offset": max(0, int(offset)),
        "index": "relevance" if query_limpa else "downloads",
    }

    try:
        resp = requests.get(
            f"{MODRINTH_API_BASE}/search",
            params=params,
            headers=HEADERS,
            timeout=10.0,
        )
        resp.raise_for_status()
        payload = resp.json() or {}
        hits = payload.get("hits", [])
        total_hits = int(payload.get("total_hits", len(hits)) or 0)
        resultados = []
        for hit in hits:
            resultados.append(
                {
                    "project_id": hit.get("project_id", ""),
                    "slug": hit.get("slug", ""),
                    "nome": hit.get("title", "Sem título"),
                    "descricao": hit.get("description", ""),
                    "tipo": hit.get("project_type", project_type),
                    "client_side": hit.get("client_side", "required"),
                    "server_side": hit.get("server_side", "required"),
                    "downloads": hit.get("downloads", 0),
                }
            )
        return True, resultados, total_hits, ""
    except requests.RequestException as e:
        logger.error(f"Erro na busca do Modrinth: {e}")
        return False, [], 0, f"Falha ao consultar Modrinth: {e}"


def buscar_modrinth(
    query: str,
    tipo: str = "Mods",
    mc_version: str = "",
    loader: str = "",
    limit: int = 25,
    offset: int = 0,
) -> Tuple[bool, List[Dict], str]:
    """Wrapper compatível retornando (ok, resultados, erro)."""
    ok, resultados, _, err = buscar_modrinth_paginado(
        query=query,
        tipo=tipo,
        mc_version=mc_version,
        loader=loader,
        limit=limit,
        offset=offset,
    )
    return ok, resultados, err


def obter_projeto_modrinth(project_id: str) -> Optional[Dict]:
    """Obtém metadados completos de um projeto (client_side, server_side, title, project_type)."""
    try:
        resp = requests.get(
            f"{MODRINTH_API_BASE}/project/{project_id}",
            headers=HEADERS,
            timeout=10.0,
        )
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        logger.error(f"Erro ao obter projeto Modrinth {project_id}: {e}")
        return None


def obter_versao_por_id(version_id: str) -> Optional[Dict]:
    """Obtém metadados de uma versão específica pelo version_id."""
    try:
        resp = requests.get(
            f"{MODRINTH_API_BASE}/version/{version_id}",
            headers=HEADERS,
            timeout=10.0,
        )
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        logger.error(f"Erro ao obter versão Modrinth {version_id}: {e}")
        return None


def obter_versao_compativel(
    project_id: str,
    mc_version: str = "",
    loader: str = "",
    project_type: str = "mod",
) -> Optional[Dict]:
    """
    Consulta /project/{id}/version filtrando por game_versions e loaders.
    Prefere versões 'release', com fallback para a versão compatível mais recente.
    """
    params: Dict[str, str] = {}
    if mc_version:
        params["game_versions"] = json.dumps([mc_version.strip()])

    loader_norm = (loader or "").strip().lower()
    if loader_norm and loader_norm != "vanilla" and project_type in ("mod", "modpack"):
        params["loaders"] = json.dumps([loader_norm])

    try:
        resp = requests.get(
            f"{MODRINTH_API_BASE}/project/{project_id}/version",
            params=params,
            headers=HEADERS,
            timeout=10.0,
        )
        resp.raise_for_status()
        versoes = resp.json() or []
        if not versoes:
            return None

        for v in versoes:
            if v.get("version_type") == "release":
                return v
        return versoes[0]
    except requests.RequestException as e:
        logger.error(f"Erro ao obter versão compatível para {project_id}: {e}")
        return None


def _selecionar_arquivo_principal(versao_data: Dict) -> Optional[Dict]:
    files = versao_data.get("files") or []
    if not files:
        return None
    for f in files:
        if f.get("primary"):
            return f
    return files[0]


def resolver_dependencias_recursivo(
    project_id: str,
    mc_version: str = "",
    loader: str = "",
    tipo: str = "mod",
    instalados_ids: Optional[Set[str]] = None,
    _visitados: Optional[Set[str]] = None,
) -> Tuple[bool, List[Dict], str]:
    """
    Resolve um mod ou textura na API do Modrinth e, recursivamente,
    todas as dependências marcadas como 'required', evitando ciclos e duplicatas.
    """
    if _visitados is None:
        _visitados = set(instalados_ids or set())

    if project_id in _visitados:
        return True, [], ""

    _visitados.add(project_id)

    projeto = obter_projeto_modrinth(project_id)
    if not projeto:
        return False, [], f"Não foi possível obter metadados do projeto '{project_id}'."

    project_type = projeto.get("project_type") or TIPO_UI_PARA_MODRINTH.get(tipo, "mod")
    versao = obter_versao_compativel(project_id, mc_version, loader, project_type)
    if not versao:
        return (
            False,
            [],
            f"Nenhuma versão compatível encontrada para '{projeto.get('title', project_id)}' "
            f"(MC {mc_version or 'qualquer'} / {loader or 'qualquer'}).",
        )

    arquivo = _selecionar_arquivo_principal(versao)
    if not arquivo:
        return False, [], f"Versão de '{projeto.get('title', project_id)}' não possui arquivos."

    hashes = arquivo.get("hashes") or {}
    tipo_manifesto = "resourcepack" if project_type == "resourcepack" else "mod"

    entrada = {
        "project_id": project_id,
        "nome": projeto.get("title", project_id),
        "tipo": tipo_manifesto,
        "filename": arquivo.get("filename", ""),
        "download_url": arquivo.get("url", ""),
        "sha1": hashes.get("sha1", ""),
        "sha512": hashes.get("sha512", ""),
        "client_side": projeto.get("client_side", "required"),
        "server_side": projeto.get("server_side", "required" if tipo_manifesto == "mod" else "unsupported"),
    }

    itens_resolvidos = [entrada]

    # Resolve dependências obrigatórias recursivamente
    dependencias = versao.get("dependencies") or []
    for dep in dependencias:
        if dep.get("dependency_type") != "required":
            continue

        dep_project_id = dep.get("project_id")
        if not dep_project_id and dep.get("version_id"):
            v_dep = obter_versao_por_id(dep["version_id"])
            if v_dep:
                dep_project_id = v_dep.get("project_id")

        if not dep_project_id or dep_project_id in _visitados:
            continue

        ok_dep, deps_itens, err_dep = resolver_dependencias_recursivo(
            project_id=dep_project_id,
            mc_version=mc_version,
            loader=loader,
            tipo="mod",
            _visitados=_visitados,
        )
        if ok_dep:
            itens_resolvidos.extend(deps_itens)
        else:
            logger.warning(f"Dependência obrigatória '{dep_project_id}' não resolvida: {err_dep}")

    return True, itens_resolvidos, ""


def extrair_itens_de_mrpack_bytes(
    mrpack_bytes: bytes,
    pack_project_id: str,
    pack_nome: str = "",
) -> Tuple[bool, List[Dict], str]:
    """
    Lê o arquivo modrinth.index.json de um .mrpack em memória via zipfile
    e extrai todos os mods/resourcepacks com suas URLs diretas e env client/server.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(mrpack_bytes), "r") as zf:
            if "modrinth.index.json" not in zf.namelist():
                return False, [], "Arquivo .mrpack inválido: modrinth.index.json ausente."

            index_data = json.loads(zf.read("modrinth.index.json").decode("utf-8"))
    except (zipfile.BadZipFile, json.JSONDecodeError, KeyError) as e:
        return False, [], f"Falha ao ler .mrpack: {e}"

    pack_title = pack_nome or index_data.get("name", pack_project_id)
    arquivos = index_data.get("files") or []
    itens: List[Dict] = []

    for arq in arquivos:
        caminho_rel = (arq.get("path") or "").replace("\\", "/")
        downloads = arq.get("downloads") or []
        if not caminho_rel or not downloads:
            continue

        if caminho_rel.startswith("mods/"):
            tipo_item = "mod"
        elif caminho_rel.startswith("resourcepacks/"):
            tipo_item = "resourcepack"
        else:
            # Ignora arquivos fora de mods/ e resourcepacks/ (ex: shaderpacks ou configs avulsas)
            continue

        filename = os.path.basename(caminho_rel)
        if not filename:
            continue

        hashes = arq.get("hashes") or {}
        sha1 = hashes.get("sha1", "")
        sha512 = hashes.get("sha512", "")
        env = arq.get("env") or {}

        client_side = env.get("client", "required")
        server_side = env.get(
            "server",
            "required" if tipo_item == "mod" else "unsupported",
        )

        hash_curto = (sha1 or sha512 or hashlib.sha1(filename.encode()).hexdigest())[:10]
        item_id = sanitizar_chave_firebase(f"mrpack_{pack_project_id}_{hash_curto}")
        nome_limpo = os.path.splitext(filename)[0]

        itens.append(
            {
                "project_id": item_id,
                "nome": f"{nome_limpo} [{pack_title}]",
                "tipo": tipo_item,
                "filename": filename,
                "download_url": downloads[0],
                "sha1": sha1,
                "sha512": sha512,
                "client_side": client_side,
                "server_side": server_side,
                "origem_modpack": pack_project_id,
            }
        )

    if not itens:
        return False, [], "O modpack não contém arquivos compatíveis em mods/ ou resourcepacks/."

    return True, itens, ""


def extrair_modpack_mrpack(
    project_id: str,
    mc_version: str = "",
    loader: str = "",
) -> Tuple[bool, List[Dict], str]:
    """
    Localiza a versão compatível de um Modpack no Modrinth, baixa o .mrpack
    em memória e extrai a lista de entradas para o manifesto do Firebase.
    """
    projeto = obter_projeto_modrinth(project_id)
    pack_nome = projeto.get("title", project_id) if projeto else project_id

    versao = obter_versao_compativel(project_id, mc_version, loader, project_type="modpack")
    if not versao:
        return (
            False,
            [],
            f"Nenhuma versão compatível encontrada para o modpack '{pack_nome}' "
            f"(MC {mc_version or 'qualquer'} / {loader or 'qualquer'}).",
        )

    arquivo = _selecionar_arquivo_principal(versao)
    if not arquivo or not arquivo.get("url"):
        return False, [], f"Arquivo .mrpack não encontrado para '{pack_nome}'."

    try:
        resp = requests.get(arquivo["url"], headers=HEADERS, timeout=30.0)
        resp.raise_for_status()
        return extrair_itens_de_mrpack_bytes(resp.content, project_id, pack_nome)
    except requests.RequestException as e:
        logger.error(f"Erro ao baixar .mrpack de {pack_nome}: {e}")
        return False, [], f"Erro ao baixar .mrpack: {e}"


def filtrar_manifesto_por_lado(manifesto: Dict[str, Dict], lado: str) -> List[Dict]:
    """
    Filtra os itens do manifesto conforme o papel:
      - lado='server': apenas mods com server_side em ('required', 'optional')
      - lado='client': mods e resourcepacks com client_side em ('required', 'optional')
    """
    if not isinstance(manifesto, dict):
        return []

    aceitos = ("required", "optional")
    filtrados = []
    for item_id, item in manifesto.items():
        if not isinstance(item, dict):
            continue
        if not item.get("download_url") or not item.get("filename"):
            continue

        tipo = item.get("tipo", "mod")
        if lado == "server":
            if tipo == "mod" and item.get("server_side", "required") in aceitos:
                filtrados.append(item)
        else:
            if item.get("client_side", "required") in aceitos:
                filtrados.append(item)
    return filtrados


def _baixar_item_unico(item: Dict, destino_dir: str) -> Tuple[str, str, str]:
    """
    Baixa um único arquivo se ainda não existir com o hash esperado.
    Retorna (filename, status ['pulado'|'baixado'|'erro'], mensagem).
    """
    filename = os.path.basename(item["filename"])
    destino_final = os.path.join(destino_dir, filename)
    sha1 = item.get("sha1", "")
    sha512 = item.get("sha512", "")

    if _arquivo_valido_local(destino_final, sha1=sha1, sha512=sha512):
        return filename, "pulado", ""

    os.makedirs(destino_dir, exist_ok=True)
    destino_tmp = destino_final + ".relay_tmp"

    try:
        with requests.get(item["download_url"], headers=HEADERS, stream=True, timeout=30.0) as resp:
            resp.raise_for_status()
            with open(destino_tmp, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)

        if sha1 and _calcular_hash_arquivo(destino_tmp, "sha1") != sha1.lower():
            os.remove(destino_tmp)
            return filename, "erro", "Hash SHA-1 não corresponde."
        if not sha1 and sha512 and _calcular_hash_arquivo(destino_tmp, "sha512") != sha512.lower():
            os.remove(destino_tmp)
            return filename, "erro", "Hash SHA-512 não corresponde."

        os.replace(destino_tmp, destino_final)
        return filename, "baixado", ""
    except Exception as e:
        if os.path.exists(destino_tmp):
            try:
                os.remove(destino_tmp)
            except OSError:
                pass
        return filename, "erro", str(e)


def _limpar_arquivos_obsoletos(pasta: str, filenames_validos: Set[str]) -> None:
    """Remove mods/texturas antigos que não fazem mais parte do manifesto atual."""
    if not pasta or not os.path.isdir(pasta):
        return
    for nome in os.listdir(pasta):
        if nome.startswith("."):
            continue
        caminho = os.path.join(pasta, nome)
        if os.path.isfile(caminho) and nome not in filenames_validos:
            if nome.endswith((".jar", ".zip", ".relay_tmp")):
                try:
                    os.remove(caminho)
                except OSError as e:
                    logger.warning(f"Não foi possível remover arquivo obsoleto {caminho}: {e}")


def sincronizar_conteudo_paralelo(
    manifesto: Dict[str, Dict],
    lado: str,
    pasta_mods: str,
    pasta_resourcepacks: Optional[str] = None,
    callback_status: Optional[Callable[[str, str], None]] = None,
    max_workers: int = 5,
    limpar_obsoletos: bool = True,
) -> Dict[str, int]:
    """
    Sincroniza em paralelo (ThreadPoolExecutor) todos os itens do manifesto
    aplicáveis ao lado ('server' ou 'client'), pulando arquivos com hash idêntico.
    """
    itens = filtrar_manifesto_por_lado(manifesto, lado)
    resumo = {"total": len(itens), "baixados": 0, "pulados": 0, "erros": 0}

    os.makedirs(pasta_mods, exist_ok=True)
    if pasta_resourcepacks:
        os.makedirs(pasta_resourcepacks, exist_ok=True)

    mods_esperados: Set[str] = set()
    packs_esperados: Set[str] = set()
    tarefas: List[Tuple[Dict, str]] = []

    for item in itens:
        tipo = item.get("tipo", "mod")
        filename = os.path.basename(item["filename"])
        if tipo == "resourcepack" and pasta_resourcepacks:
            packs_esperados.add(filename)
            tarefas.append((item, pasta_resourcepacks))
        elif tipo == "mod":
            mods_esperados.add(filename)
            tarefas.append((item, pasta_mods))

    if limpar_obsoletos:
        _limpar_arquivos_obsoletos(pasta_mods, mods_esperados)
        if pasta_resourcepacks:
            _limpar_arquivos_obsoletos(pasta_resourcepacks, packs_esperados)

    if not tarefas:
        return resumo

    if callback_status:
        etiqueta = "servidor" if lado == "server" else "cliente"
        callback_status(f"Sincronizando {len(tarefas)} item(ns) ({etiqueta})...", "orange")

    workers = max(1, min(max_workers, len(tarefas)))
    concluidos = 0

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futuros = {
            executor.submit(_baixar_item_unico, item, dest): item
            for item, dest in tarefas
        }
        for futuro in as_completed(futuros):
            filename, status, err = futuro.result()
            concluidos += 1
            if status == "baixado":
                resumo["baixados"] += 1
            elif status == "pulado":
                resumo["pulados"] += 1
            else:
                resumo["erros"] += 1
                logger.error(f"Erro ao baixar '{filename}': {err}")

            if callback_status and (concluidos == len(tarefas) or concluidos % 3 == 0):
                callback_status(
                    f"Conteúdo ({concluidos}/{len(tarefas)}): {resumo['baixados']} baixado(s), {resumo['pulados']} em cache",
                    "orange",
                )

    return resumo


def exportar_manifesto_para_mrpack(
    manifesto: Dict[str, Dict],
    destino_mrpack: str,
    nome_pack: str = "Relay Modpack",
    mc_version: str = "",
    loader: str = "",
) -> Tuple[bool, str]:
    """
    Gera um arquivo .mrpack (zip contendo modrinth.index.json no padrão oficial do Modrinth)
    a partir do manifesto de conteúdo salvo no Firebase.
    """
    if not isinstance(manifesto, dict) or not manifesto:
        return False, "O manifesto está vazio. Adicione mods ou texturas antes de exportar."

    if not destino_mrpack:
        return False, "Caminho de destino inválido."

    arquivos_index = []
    for item_id, item in manifesto.items():
        if not isinstance(item, dict):
            continue
        url = (item.get("download_url") or "").strip()
        filename = os.path.basename((item.get("filename") or "").strip())
        if not url or not filename:
            continue

        tipo = item.get("tipo", "mod")
        pasta_rel = "resourcepacks" if tipo == "resourcepack" else "mods"
        hashes = {}
        if item.get("sha1"):
            hashes["sha1"] = str(item["sha1"]).lower()
        if item.get("sha512"):
            hashes["sha512"] = str(item["sha512"]).lower()

        arquivos_index.append(
            {
                "path": f"{pasta_rel}/{filename}",
                "hashes": hashes,
                "env": {
                    "client": item.get("client_side", "required"),
                    "server": item.get("server_side", "required" if tipo == "mod" else "unsupported"),
                },
                "downloads": [url],
                "fileSize": int(item.get("file_size", 0) or 0),
            }
        )

    if not arquivos_index:
        return False, "Nenhum item válido encontrado no manifesto para exportar."

    dependencias = {}
    if mc_version:
        dependencias["minecraft"] = mc_version.strip()
    loader_map = {
        "fabric": "fabric-loader",
        "forge": "forge",
        "neoforge": "neoforge",
        "quilt": "quilt-loader",
    }
    loader_norm = (loader or "").strip().lower()
    if loader_norm in loader_map:
        dependencias[loader_map[loader_norm]] = "*"

    index_json = {
        "formatVersion": 1,
        "game": "minecraft",
        "versionId": "1.0.0",
        "name": (nome_pack or "Relay Modpack").strip(),
        "summary": "Exportado pelo Relay Orchestrator",
        "files": arquivos_index,
        "dependencies": dependencias,
    }

    try:
        pasta_dest = os.path.dirname(os.path.abspath(destino_mrpack))
        if pasta_dest:
            os.makedirs(pasta_dest, exist_ok=True)
        with zipfile.ZipFile(destino_mrpack, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "modrinth.index.json",
                json.dumps(index_json, indent=2, ensure_ascii=False),
            )
        return True, f".mrpack exportado com {len(arquivos_index)} item(ns)."
    except Exception as e:
        logger.error(f"Erro ao exportar .mrpack: {e}")
        return False, f"Erro ao gerar .mrpack: {e}"
