import time
import requests
from typing import Tuple, Optional, Dict, Any

from auth_manager import rtdb_request


def get_cluster_state(URL_CLUSTER: str, auth_token: Optional[str] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Obtém o estado atual do cluster e o ETag correspondente no Firebase Realtime Database,
    usando o helper autenticado (com renovação automática em HTTP 401).
    """
    headers = {
        'X-Firebase-ETag': 'true'
    }

    try:
        response = rtdb_request("GET", URL_CLUSTER, headers=headers, timeout=5.0)
        response.raise_for_status()

        estado = response.json()
        etag = response.headers.get('ETag')

        return estado, etag

    except requests.exceptions.Timeout:
        print("Erro: Tempo limite de requisição (Timeout) atingido ao buscar o estado do cluster.")
        return None, None
    except requests.exceptions.RequestException as e:
        print(f"Erro de rede ao buscar o estado do cluster: {e}")
        return None, None


def acquire_lock(URL_CLUSTER: str, auth_token: Optional[str], my_ip: str, current_etag: str) -> bool:
    """
    Tenta adquirir o lock de liderança (Leader Election) usando uma requisição condicional (ETag).
    Para evitar Condição de Corrida (Split-Brain), a atualização só é feita se o ETag bater.
    """
    headers = {
        'if-match': current_etag
    }

    novo_estado = {
        "status": "ONLINE",
        "host_ativo_ip": my_ip,
        "timestamp_ultimo_save": int(time.time())
    }

    try:
        response = rtdb_request("PUT", URL_CLUSTER, headers=headers, json=novo_estado, timeout=5.0)

        if response.status_code == 200:
            return True

        if response.status_code == 412:
            print("Conflito: Outro nó adquiriu o lock antes (Erro 412).")
            return False

        response.raise_for_status()
        return False

    except requests.exceptions.Timeout:
        print("Erro: Tempo limite de requisição (Timeout) atingido ao tentar adquirir o lock.")
        return False
    except requests.exceptions.RequestException as e:
        print(f"Erro de rede ao tentar adquirir o lock: {e}")
        return False
