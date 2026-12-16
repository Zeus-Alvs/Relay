import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import auth_manager
import engine_manager
import world_manager
import mod_manager
import minecraft_sync
import backup_manager
import server_executor
import gestor_banco


class TestModManager(unittest.TestCase):
    def test_parse_motor_info(self):
        self.assertEqual(mod_manager.parse_motor_info("Fabric 1.20.1"), ("1.20.1", "fabric"))
        self.assertEqual(mod_manager.parse_motor_info("forge-1.19.2"), ("1.19.2", "forge"))
        self.assertEqual(mod_manager.parse_motor_info("NeoForge 1.21"), ("1.21", "neoforge"))
        self.assertEqual(mod_manager.parse_motor_info("Fabric-26.1.2"), ("26.1.2", "fabric"))
        self.assertEqual(mod_manager.parse_motor_info("Paper-26.1.2"), ("26.1.2", "paper"))
        self.assertEqual(mod_manager.parse_motor_info("Vanilla-26.3"), ("26.3", "vanilla"))
        self.assertEqual(mod_manager.parse_motor_info("1.20.4"), ("1.20.4", ""))
        self.assertEqual(mod_manager.parse_motor_info("Vazio"), ("", ""))

    def test_tipos_permitidos_e_busca_paginada_por_motor(self):
        self.assertEqual(mod_manager.tipos_permitidos_para_motor("vanilla"), ["Texturas"])
        self.assertEqual(mod_manager.tipos_permitidos_para_motor("paper"), ["Plugins", "Texturas"])
        self.assertEqual(mod_manager.tipos_permitidos_para_motor("fabric"), ["Mods", "Modpacks", "Texturas"])

        # Vanilla bloqueia busca de Mods
        ok_v, res_v, total_v, _ = mod_manager.buscar_modrinth_paginado("", tipo="Mods", mc_version="26.3", loader="vanilla")
        self.assertTrue(ok_v)
        self.assertEqual(res_v, [])
        self.assertEqual(total_v, 0)

        # Paper usa categories:paper, index=downloads quando query vazia e retorna total_hits + offset
        captured = {}
        class FakeResp:
            def raise_for_status(self): pass
            def json(self):
                return {
                    "total_hits": 4321,
                    "hits": [{"project_id": "p1", "title": "Essentials", "project_type": "mod"}],
                }

        def fake_get(url, params=None, **kw):
            captured["params"] = params
            return FakeResp()

        with patch.object(mod_manager.requests, "get", side_effect=fake_get):
            ok_p, res_p, total_p, err_p = mod_manager.buscar_modrinth_paginado(
                "", tipo="Plugins", mc_version="1.21.4", loader="paper", limit=25, offset=50
            )
        self.assertTrue(ok_p, err_p)
        self.assertEqual(total_p, 4321)
        self.assertEqual(len(res_p), 1)
        self.assertEqual(captured["params"]["offset"], 50)
        self.assertEqual(captured["params"]["index"], "downloads")
        facets = json.loads(captured["params"]["facets"])
        self.assertIn(["categories:paper"], facets)
        self.assertIn(["versions:1.21.4"], facets)

    def test_extrair_itens_de_mrpack_bytes(self):
        index = {
            "name": "Pack Teste",
            "files": [
                {
                    "path": "mods/sodium-0.5.jar",
                    "hashes": {"sha1": "abc1234567890"},
                    "env": {"client": "required", "server": "unsupported"},
                    "downloads": ["https://cdn.modrinth.com/sodium-0.5.jar"],
                },
                {
                    "path": "mods/lithium-0.11.jar",
                    "hashes": {"sha1": "def9876543210"},
                    "env": {"client": "optional", "server": "required"},
                    "downloads": ["https://cdn.modrinth.com/lithium-0.11.jar"],
                },
                {
                    "path": "resourcepacks/faithful.zip",
                    "hashes": {"sha1": "112233445566"},
                    "env": {"client": "required", "server": "unsupported"},
                    "downloads": ["https://cdn.modrinth.com/faithful.zip"],
                },
                {
                    "path": "config/ignored.toml",
                    "hashes": {"sha1": "999999999999"},
                    "downloads": ["https://cdn.modrinth.com/ignored.toml"],
                },
            ],
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("modrinth.index.json", json.dumps(index))

        ok, itens, err = mod_manager.extrair_itens_de_mrpack_bytes(buf.getvalue(), "pack123", "Pack Teste")
        self.assertTrue(ok, err)
        self.assertEqual(len(itens), 3)
        tipos = {i["filename"]: i["tipo"] for i in itens}
        self.assertEqual(tipos["sodium-0.5.jar"], "mod")
        self.assertEqual(tipos["lithium-0.11.jar"], "mod")
        self.assertEqual(tipos["faithful.zip"], "resourcepack")

    def test_resolver_dependencias_recursivo_sem_duplicatas(self):
        projetos = {
            "modA": {"title": "Mod A", "project_type": "mod", "client_side": "required", "server_side": "required"},
            "modB": {"title": "Mod B", "project_type": "mod", "client_side": "required", "server_side": "required"},
            "modC": {"title": "Mod C", "project_type": "mod", "client_side": "optional", "server_side": "required"},
        }
        versoes = {
            "modA": {
                "version_type": "release",
                "files": [{"primary": True, "filename": "a.jar", "url": "https://ex/a.jar", "hashes": {"sha1": "111"}}],
                "dependencies": [
                    {"project_id": "modB", "dependency_type": "required"},
                    {"project_id": "modOpt", "dependency_type": "optional"},
                ],
            },
            "modB": {
                "version_type": "release",
                "files": [{"primary": True, "filename": "b.jar", "url": "https://ex/b.jar", "hashes": {"sha1": "222"}}],
                "dependencies": [
                    {"project_id": "modC", "dependency_type": "required"},
                    {"project_id": "modA", "dependency_type": "required"},  # ciclo proposital
                ],
            },
            "modC": {
                "version_type": "release",
                "files": [{"primary": True, "filename": "c.jar", "url": "https://ex/c.jar", "hashes": {"sha1": "333"}}],
                "dependencies": [],
            },
        }

        with patch.object(mod_manager, "obter_projeto_modrinth", side_effect=lambda pid: projetos.get(pid)), \
             patch.object(mod_manager, "obter_versao_compativel", side_effect=lambda pid, *a, **kw: versoes.get(pid)):
            ok, itens, err = mod_manager.resolver_dependencias_recursivo("modA", "1.20.1", "fabric")

        self.assertTrue(ok, err)
        ids = [i["project_id"] for i in itens]
        self.assertEqual(ids, ["modA", "modB", "modC"])

    def test_filtrar_manifesto_client_vs_server(self):
        manifesto = {
            "sodium": {
                "project_id": "sodium", "tipo": "mod", "filename": "sodium.jar",
                "download_url": "https://ex/s.jar", "client_side": "required", "server_side": "unsupported",
            },
            "lithium": {
                "project_id": "lithium", "tipo": "mod", "filename": "lithium.jar",
                "download_url": "https://ex/l.jar", "client_side": "optional", "server_side": "required",
            },
            "pack": {
                "project_id": "pack", "tipo": "resourcepack", "filename": "pack.zip",
                "download_url": "https://ex/p.zip", "client_side": "required", "server_side": "unsupported",
            },
        }
        server_itens = mod_manager.filtrar_manifesto_por_lado(manifesto, "server")
        client_itens = mod_manager.filtrar_manifesto_por_lado(manifesto, "client")

        self.assertEqual([i["project_id"] for i in server_itens], ["lithium"])
        self.assertEqual(sorted(i["project_id"] for i in client_itens), ["lithium", "pack", "sodium"])

    def test_sincronizar_pula_arquivo_com_mesmo_hash(self):
        conteudo = b"conteudo-do-mod-jar"
        sha1 = hashlib.sha1(conteudo).hexdigest()
        manifesto = {
            "m1": {
                "project_id": "m1", "tipo": "mod", "filename": "m1.jar",
                "download_url": "https://ex/m1.jar", "sha1": sha1,
                "client_side": "required", "server_side": "required",
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            pasta_mods = os.path.join(tmp, "mods")
            os.makedirs(pasta_mods, exist_ok=True)
            with open(os.path.join(pasta_mods, "m1.jar"), "wb") as f:
                f.write(conteudo)

            with patch.object(mod_manager.requests, "get", side_effect=AssertionError("Não deveria baixar arquivo em cache")):
                resumo = mod_manager.sincronizar_conteudo_paralelo(manifesto, "server", pasta_mods)

            self.assertEqual(resumo["pulados"], 1)
            self.assertEqual(resumo["baixados"], 0)
            self.assertEqual(resumo["erros"], 0)


class TestMinecraftSync(unittest.TestCase):
    def test_swap_seguro_e_restauracao(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = os.path.join(tmp, "relay")
            mc_dir = os.path.join(tmp, ".minecraft")
            os.makedirs(os.path.join(mc_dir, "mods"), exist_ok=True)
            # Mod pessoal do jogador
            with open(os.path.join(mc_dir, "mods", "meu_mod_pessoal.jar"), "wb") as f:
                f.write(b"pessoal")

            # Mod do servidor ABC123 no perfil isolado
            pasta_mods, _ = minecraft_sync.obter_pastas_perfil(base_dir, "ABC123")
            with open(os.path.join(pasta_mods, "mod_servidor.jar"), "wb") as f:
                f.write(b"servidor")

            # 1. Ativa perfil do servidor
            ok, msg = minecraft_sync.ativar_perfil_servidor(base_dir, "ABC123", minecraft_dir=mc_dir)
            self.assertTrue(ok, msg)
            self.assertTrue(os.path.isfile(os.path.join(mc_dir, "mods", "mod_servidor.jar")))
            self.assertTrue(os.path.isfile(os.path.join(mc_dir, "mods_backup_relay_pessoal", "meu_mod_pessoal.jar")))
            self.assertFalse(os.path.exists(os.path.join(mc_dir, "mods", "meu_mod_pessoal.jar")))

            # 2. Chamada duplicada (idempotência) não corrompe backup
            ok2, _ = minecraft_sync.ativar_perfil_servidor(base_dir, "ABC123", minecraft_dir=mc_dir)
            self.assertTrue(ok2)
            self.assertTrue(os.path.isfile(os.path.join(mc_dir, "mods_backup_relay_pessoal", "meu_mod_pessoal.jar")))

            # 3. Restaura perfil original
            ok3, msg3 = minecraft_sync.restaurar_perfil_original(base_dir)
            self.assertTrue(ok3, msg3)
            self.assertTrue(os.path.isfile(os.path.join(mc_dir, "mods", "meu_mod_pessoal.jar")))
            self.assertFalse(os.path.exists(os.path.join(mc_dir, "mods_backup_relay_pessoal")))
            self.assertTrue(os.path.isfile(os.path.join(base_dir, "perfis", "ABC123", "mods", "mod_servidor.jar")))

    def test_salvar_e_ler_pasta_minecraft(self):
        with tempfile.TemporaryDirectory() as tmp:
            custom = os.path.join(tmp, "custom_mc")
            ok, res = minecraft_sync.salvar_pasta_minecraft(tmp, custom)
            self.assertTrue(ok)
            self.assertEqual(minecraft_sync.obter_pasta_minecraft(tmp), os.path.normpath(custom))


class TestFase2Modules(unittest.TestCase):
    def test_exportar_manifesto_para_mrpack(self):
        manifesto = {
            "sodium": {
                "project_id": "sodium",
                "nome": "Sodium",
                "tipo": "mod",
                "filename": "sodium-0.5.jar",
                "download_url": "https://cdn.modrinth.com/sodium-0.5.jar",
                "sha1": "abc123",
                "client_side": "required",
                "server_side": "unsupported",
            },
            "pack1": {
                "project_id": "pack1",
                "nome": "Faithful",
                "tipo": "resourcepack",
                "filename": "faithful.zip",
                "download_url": "https://cdn.modrinth.com/faithful.zip",
                "sha1": "def456",
                "client_side": "required",
                "server_side": "unsupported",
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            destino = os.path.join(tmp, "meu_pack.mrpack")
            ok, msg = mod_manager.exportar_manifesto_para_mrpack(
                manifesto, destino, nome_pack="Relay Pack", mc_version="1.20.1", loader="fabric"
            )
            self.assertTrue(ok, msg)
            self.assertTrue(os.path.isfile(destino))
            with zipfile.ZipFile(destino, "r") as zf:
                self.assertIn("modrinth.index.json", zf.namelist())
                idx = json.loads(zf.read("modrinth.index.json").decode("utf-8"))
                self.assertEqual(idx["formatVersion"], 1)
                self.assertEqual(idx["dependencies"]["minecraft"], "1.20.1")
                self.assertEqual(idx["dependencies"]["fabric-loader"], "*")
                paths = sorted(f["path"] for f in idx["files"])
                self.assertEqual(paths, ["mods/sodium-0.5.jar", "resourcepacks/faithful.zip"])

    def test_backup_zip_e_extracao_apenas_world(self):
        with tempfile.TemporaryDirectory() as tmp:
            world_dir = os.path.join(tmp, "world")
            os.makedirs(os.path.join(world_dir, "region"), exist_ok=True)
            with open(os.path.join(world_dir, "level.dat"), "wb") as f:
                f.write(b"leveldata")
            with open(os.path.join(world_dir, "region", "r.0.0.mca"), "wb") as f:
                f.write(b"chunkdata")

            zip_path = os.path.join(tmp, "world_2026-12-03_14-30.zip")
            ok, _ = backup_manager.criar_zip_mundo(world_dir, zip_path)
            self.assertTrue(ok)
            self.assertEqual(backup_manager.formatar_nome_backup(os.path.basename(zip_path)), "03/12/2026 às 14:30")

            # Modifica world e restaura do zip
            with open(os.path.join(world_dir, "level.dat"), "wb") as f:
                f.write(b"corrompido")
            ok_ext, msg_ext = backup_manager.extrair_zip_mundo(zip_path, world_dir)
            self.assertTrue(ok_ext, msg_ext)
            with open(os.path.join(world_dir, "level.dat"), "rb") as f:
                self.assertEqual(f.read(), b"leveldata")

    def test_backup_rotacao_fifo_max_5(self):
        lista_simulada = [
            {"filename": f"world_2026-12-0{i}_10-00.zip", "label": f"0{i}/12/2026 às 10:00"}
            for i in range(7, 0, -1)  # 7 backups (do mais novo ao mais antigo)
        ]
        deletados = []

        class FakeProc:
            returncode = 0
            stdout = ""
            stderr = ""

        def fake_run(cmd, **kw):
            if "deletefile" in cmd:
                deletados.append(cmd[2].split("/")[-1])
            return FakeProc()

        with patch.object(backup_manager, "listar_backups", return_value=(True, lista_simulada, "")), \
             patch.object(backup_manager.subprocess, "run", side_effect=fake_run):
            removidos = backup_manager.aplicar_rotacao_fifo("rclone.exe", "rclone.conf", "SRV1", max_backups=5)

        self.assertEqual(removidos, 2)
        self.assertEqual(deletados, ["world_2026-12-02_10-00.zip", "world_2026-12-01_10-00.zip"])

    def test_console_buffer_500_e_envio_stdin(self):
        with server_executor._console_lock:
            server_executor._console_buffer.clear()

        for i in range(550):
            server_executor._publicar_linha_console(f"Linha {i}")

        hist = server_executor.obter_historico_console()
        self.assertEqual(len(hist), 500)
        self.assertEqual(hist[0], "Linha 50")
        self.assertEqual(hist[-1], "Linha 549")

        class FakeStdin:
            def __init__(self):
                self.escritos = []
            def write(self, data):
                self.escritos.append(data)
            def flush(self):
                pass

        class FakeProcess:
            def __init__(self):
                self.stdin = FakeStdin()
            def poll(self):
                return None

        fake_proc = FakeProcess()
        antigo = server_executor._server_process
        try:
            server_executor._server_process = fake_proc
            ok, _ = server_executor.enviar_comando_servidor("op Steve")
            self.assertTrue(ok)
            self.assertEqual(fake_proc.stdin.escritos, ["op Steve\n"])
        finally:
            server_executor._server_process = antigo

    def test_logs_atividade_limite_30_e_cargo_editor(self):
        armazenado = {"logs": [{"timestamp": i, "usuario": "u", "acao": f"a{i}"} for i in range(30)]}

        class FakeResp:
            def __init__(self, data, code=200):
                self._data = data
                self.status_code = code
            def json(self):
                return self._data

        def fake_get(url, **kw):
            return FakeResp(armazenado["logs"])

        def fake_put(url, json=None, **kw):
            armazenado["logs"] = json
            return FakeResp(json, 200)

        with patch.object(gestor_banco, "rtdb_request") as mock_req:
            def _side_effect(method, path, **kw):
                if method == "GET":
                    return FakeResp(armazenado["logs"])
                armazenado["logs"] = kw.get("json")
                return FakeResp(armazenado["logs"], 200)
            mock_req.side_effect = _side_effect
            ok = gestor_banco.registrar_log_atividade("https://db.firebaseio.com", "SRV1", "alice", "criou backup")

        self.assertTrue(ok)
        self.assertEqual(len(armazenado["logs"]), 30)
        self.assertEqual(armazenado["logs"][-1]["acao"], "criou backup")
        self.assertEqual(armazenado["logs"][0]["acao"], "a1")

        # Cargo inválido é rejeitado
        ok_inv, _ = gestor_banco.definir_cargo_membro("https://db.firebaseio.com", "uid_bob", "SRV1", "superadmin")
        self.assertFalse(ok_inv)


class TestFirebaseAuthMigration(unittest.TestCase):
    def setUp(self):
        auth_manager.limpar_sessao()

    def tearDown(self):
        auth_manager.limpar_sessao()

    def test_login_e_traducao_de_erros(self):
        class FakeResp:
            def __init__(self, status, data):
                self.status_code = status
                self._data = data
                self.content = json.dumps(data).encode("utf-8")
            def json(self):
                return self._data

        with patch.object(auth_manager, "get_api_key", return_value="FAKE_KEY"), \
             patch.object(auth_manager.requests, "post", return_value=FakeResp(400, {"error": {"message": "INVALID_LOGIN_CREDENTIALS"}})):
            ok, _, err = auth_manager.login_email_senha("a@b.com", "errada")
            self.assertFalse(ok)
            self.assertIn("incorretos", err.lower())

        with patch.object(auth_manager, "get_api_key", return_value="FAKE_KEY"), \
             patch.object(auth_manager.requests, "post", return_value=FakeResp(200, {
                 "idToken": "tok_1", "refreshToken": "ref_1", "localId": "uid_123", "email": "a@b.com", "expiresIn": "3600"
             })):
            ok, sess, err = auth_manager.login_email_senha("a@b.com", "123456")
            self.assertTrue(ok, err)
            self.assertEqual(sess["uid"], "uid_123")
            self.assertEqual(auth_manager.obter_id_token(), "tok_1")

    def test_cadastro_salva_apenas_nome_email_meus_servidores_sem_senha(self):
        salvo = {}

        class FakeResp:
            status_code = 200
            def json(self):
                return salvo.get("payload")

        def fake_rtdb(method, path, **kw):
            salvo["path"] = path
            salvo["payload"] = kw.get("json")
            return FakeResp()

        with patch.object(gestor_banco, "cadastrar_email_senha", return_value=(True, {
            "id_token": "tok_new", "refresh_token": "ref_new", "uid": "uid_abc", "email": "neo@relay.gg"
        }, "")), patch.object(gestor_banco, "rtdb_request", side_effect=fake_rtdb):
            ok, dados = gestor_banco.cadastrar_usuario("https://db.firebaseio.com", "neo@relay.gg", "supersecret", "Neo")

        self.assertTrue(ok)
        self.assertEqual(salvo["path"], "/usuarios/uid_abc.json")
        self.assertEqual(salvo["payload"], {"nome": "Neo", "email": "neo@relay.gg", "meus_servidores": {}})
        self.assertNotIn("senha", salvo["payload"])
        self.assertNotIn("senha_hash", salvo["payload"])
        self.assertEqual(dados["uid"], "uid_abc")

    def test_rtdb_request_renova_token_automaticamente_em_401(self):
        auth_manager.definir_sessao("tok_expirado", "ref_valido", "uid_1", "u@test.com", "User")
        chamadas = []

        class FakeResp:
            def __init__(self, status, data):
                self.status_code = status
                self._data = data
                self.content = json.dumps(data).encode("utf-8")
            def json(self):
                return self._data

        def fake_request(method, url, params=None, **kw):
            chamadas.append(params.get("auth"))
            if params.get("auth") == "tok_expirado":
                return FakeResp(401, {"error": "Auth token is expired"})
            return FakeResp(200, {"status": "ONLINE"})

        def fake_post(url, params=None, json=None, **kw):
            return FakeResp(200, {
                "id_token": "tok_renovado",
                "refresh_token": "ref_valido_2",
                "user_id": "uid_1",
                "expires_in": "3600",
            })

        with patch.object(auth_manager, "get_api_key", return_value="FAKE_KEY"), \
             patch.object(auth_manager.requests, "request", side_effect=fake_request), \
             patch.object(auth_manager.requests, "post", side_effect=fake_post):
            resp = auth_manager.rtdb_request("GET", "/servidores/SRV1/cluster.json", db_url="https://db.firebaseio.com")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(chamadas, ["tok_expirado", "tok_renovado"])
        self.assertEqual(auth_manager.obter_id_token(), "tok_renovado")

    def test_enviar_recuperacao_senha(self):
        class FakeResp:
            status_code = 200
            content = b'{"email": "a@b.com"}'
            def json(self):
                return {"email": "a@b.com"}

        with patch.object(auth_manager, "get_api_key", return_value="FAKE_KEY"), \
             patch.object(auth_manager.requests, "post", return_value=FakeResp()) as mock_post:
            ok, msg = auth_manager.enviar_recuperacao_senha("a@b.com")

        self.assertTrue(ok, msg)
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["json"], {"requestType": "PASSWORD_RESET", "email": "a@b.com"})

    def test_google_oauth_loopback_e_state(self):
        import threading as _th
        import urllib.parse as _up
        import urllib.request as _ur

        def fake_open(url):
            parsed = _up.urlparse(url)
            qs = _up.parse_qs(parsed.query)
            redirect_uri = qs["redirect_uri"][0]
            state = qs["state"][0]

            def _hit_callback():
                cb_url = f"{redirect_uri}/?code=CODE_GOOGLE_999&state={state}"
                with _ur.urlopen(cb_url, timeout=5) as r:
                    body = r.read().decode("utf-8")
                    assert "Login concluído!" in body

            _th.Thread(target=_hit_callback, daemon=True).start()
            return True

        with patch.object(auth_manager.webbrowser, "open", side_effect=fake_open):
            ok, code, redirect_uri, err = auth_manager._aguardar_callback_oauth_google("CID_TEST", timeout_segundos=10)

        self.assertTrue(ok, err)
        self.assertEqual(code, "CODE_GOOGLE_999")
        self.assertTrue(redirect_uri.startswith("http://127.0.0.1:"))

    def test_google_sign_in_with_idp_e_primeiro_acesso_vs_existente(self):
        class FakeResp:
            def __init__(self, status, data):
                self.status_code = status
                self._data = data
                self.content = json.dumps(data).encode("utf-8")
            def json(self):
                return self._data

        posts = []
        def fake_post(url, **kw):
            posts.append((url, kw))
            if "oauth2.googleapis.com" in url:
                return FakeResp(200, {"id_token": "G_ID_TOK"})
            return FakeResp(200, {
                "idToken": "FB_TOK",
                "refreshToken": "FB_REF",
                "localId": "uid_g1",
                "email": "player@gmail.com",
                "displayName": "Player One",
                "expiresIn": "3600",
            })

        with patch.object(auth_manager.requests, "post", side_effect=fake_post):
            ok, sess, err = auth_manager.autenticar_google_no_firebase(
                "CODE_1", "http://127.0.0.1:54321", "CID", "CSEC", "FB_KEY"
            )

        self.assertTrue(ok, err)
        self.assertEqual(sess["uid"], "uid_g1")
        self.assertEqual(posts[1][1]["json"]["postBody"], "id_token=G_ID_TOK&providerId=google.com")

        # 1. Primeiro acesso: não existe no RTDB -> cria perfil
        gravado = {}
        def fake_rtdb_novo(method, path, **kw):
            if method == "GET":
                return FakeResp(200, None)
            gravado["method"] = method
            gravado["path"] = path
            gravado["payload"] = kw.get("json")
            return FakeResp(200, gravado["payload"])

        with patch.object(gestor_banco, "login_com_google", return_value=(True, sess, "")), \
             patch.object(gestor_banco, "rtdb_request", side_effect=fake_rtdb_novo):
            ok1, ret1 = gestor_banco.fazer_login_google("https://db.firebaseio.com")

        self.assertTrue(ok1)
        self.assertEqual(gravado["method"], "PUT")
        self.assertEqual(gravado["path"], "/usuarios/uid_g1.json")
        self.assertEqual(gravado["payload"], {"nome": "Player One", "email": "player@gmail.com", "meus_servidores": {}})

        # 2. Usuário já existe: NÃO sobrescreve nome nem meus_servidores
        chamadas_existente = []
        def fake_rtdb_existente(method, path, **kw):
            chamadas_existente.append(method)
            return FakeResp(200, {"nome": "NickCustom", "email": "player@gmail.com", "meus_servidores": {"SRV1": "admin"}})

        with patch.object(gestor_banco, "login_com_google", return_value=(True, sess, "")), \
             patch.object(gestor_banco, "rtdb_request", side_effect=fake_rtdb_existente):
            ok2, ret2 = gestor_banco.fazer_login_google("https://db.firebaseio.com")

        self.assertTrue(ok2)
        self.assertEqual(chamadas_existente, ["GET"])
        self.assertEqual(ret2["nome"], "NickCustom")

    @unittest.skipUnless(os.name == "nt", "Mutex nomeado do Windows apenas em ambiente NT")
    def test_trava_instancia_unica_windows(self):
        import ctypes
        import launcher
        nome_teste = f"Local\\RelayTestSingleInstance_{os.getpid()}"
        # Primeira aquisição deve suceder
        self.assertTrue(launcher.adquirir_trava_instancia_unica(nome_teste))
        # Segunda aquisição com o mesmo nome deve falhar (bloqueia segunda instância)
        self.assertFalse(launcher.adquirir_trava_instancia_unica(nome_teste))
        # Libera handle do teste
        if launcher._SINGLE_INSTANCE_MUTEX:
            ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(launcher._SINGLE_INSTANCE_MUTEX)
            launcher._SINGLE_INSTANCE_MUTEX = None


class TestEngineManager(unittest.TestCase):
    def setUp(self):
        with engine_manager._cache_lock:
            engine_manager._cache_versoes.clear()

    def test_listar_versoes_vanilla_paper_fabric_e_cache(self):
        chamadas = []

        class FakeResp:
            def __init__(self, data):
                self._data = data
            def raise_for_status(self):
                pass
            def json(self):
                return self._data

        def fake_get(url, headers=None, timeout=None, **kw):
            self.assertIn("Relay-Minecraft-Orchestrator", (headers or {}).get("User-Agent", ""))
            chamadas.append(url)
            if "piston-meta.mojang.com" in url:
                return FakeResp({
                    "versions": [
                        {"id": "26.1.2", "type": "release", "url": "https://mojang/26.1.2.json"},
                        {"id": "26w01a", "type": "snapshot", "url": "https://mojang/snap.json"},
                        {"id": "1.21.4", "type": "release", "url": "https://mojang/1.21.4.json"},
                    ]
                })
            if "fill.papermc.io/v3/projects/paper/versions" in url:
                return FakeResp({
                    "versions": [
                        {"version": {"id": "26.1.2"}},
                        {"version": {"id": "1.21.4"}},
                    ]
                })
            if "meta.fabricmc.net/v2/versions/game" in url:
                return FakeResp([
                    {"version": "26.1.2", "stable": True},
                    {"version": "26w01a", "stable": False},
                    {"version": "1.21.4", "stable": True},
                ])
            raise AssertionError(f"URL inesperada: {url}")

        with patch.object(engine_manager.requests, "get", side_effect=fake_get):
            self.assertEqual(engine_manager.listar_versoes("Vanilla"), ["26.1.2", "1.21.4"])
            self.assertEqual(engine_manager.listar_versoes("Paper"), ["26.1.2", "1.21.4"])
            self.assertEqual(engine_manager.listar_versoes("Fabric"), ["26.1.2", "1.21.4"])
            # Segunda chamada usa cache em memória (não dispara novo GET)
            self.assertEqual(engine_manager.listar_versoes("Paper"), ["26.1.2", "1.21.4"])

        self.assertEqual(len(chamadas), 3)

    def test_garantir_motor_local_e_download_atomico_paper_fabric_vanilla(self):
        class FakeStreamResp:
            def __init__(self, payload_bytes):
                self._payload = payload_bytes
                self.headers = {"Content-Length": str(len(payload_bytes))}
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass
            def raise_for_status(self):
                pass
            def iter_content(self, chunk_size=65536):
                yield self._payload

        class FakeJsonResp:
            def __init__(self, data):
                self._data = data
            def raise_for_status(self):
                pass
            def json(self):
                return self._data

        def fake_get(url, headers=None, stream=False, timeout=None, **kw):
            if stream:
                return FakeStreamResp(b"JAR_BYTES_" + url.encode("utf-8"))
            if "fill.papermc.io/v3/projects/paper/versions/26.1.2/builds/latest" in url:
                return FakeJsonResp({"downloads": {"server:default": {"url": "https://fill.papermc.io/dl/paper-26.1.2.jar"}}})
            if "meta.fabricmc.net/v2/versions/loader" in url:
                return FakeJsonResp([{"version": "0.16.10", "stable": True}])
            if "meta.fabricmc.net/v2/versions/installer" in url:
                return FakeJsonResp([{"version": "1.0.1", "stable": True}])
            if "piston-meta.mojang.com" in url:
                return FakeJsonResp({"versions": [{"id": "26.3", "type": "release", "url": "https://mojang/26.3.json"}]})
            if url == "https://mojang/26.3.json":
                return FakeJsonResp({"downloads": {"server": {"url": "https://mojang/server-26.3.jar"}}})
            raise AssertionError(f"URL inesperada: {url}")

        with tempfile.TemporaryDirectory() as tmp:
            progresso = []
            with patch.object(engine_manager.requests, "get", side_effect=fake_get):
                jar_paper = engine_manager.garantir_motor("Paper-26.1.2", tmp, callback_progresso=lambda b, t: progresso.append((b, t)))
                jar_fabric = engine_manager.garantir_motor("Fabric-26.1.2", tmp)
                jar_vanilla = engine_manager.garantir_motor("Vanilla-26.3", tmp)

            self.assertTrue(os.path.isfile(jar_paper))
            self.assertTrue(os.path.isfile(jar_fabric))
            self.assertTrue(os.path.isfile(jar_vanilla))
            self.assertFalse(os.path.exists(jar_paper + ".tmp"))
            self.assertTrue(len(progresso) > 0)

            # Segunda chamada encontra o arquivo local e NÃO chama requests.get
            with patch.object(engine_manager.requests, "get", side_effect=AssertionError("Não deveria baixar novamente")):
                jar_cache = engine_manager.garantir_motor("Paper-26.1.2", tmp)
            self.assertEqual(jar_cache, jar_paper)

    def test_garantir_eula(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Não existe -> cria com eula=true
            p = engine_manager.garantir_eula(tmp)
            with open(p, "r", encoding="utf-8") as f:
                self.assertIn("eula=true", f.read())

            # 2. Existe com eula=false -> corrige para eula=true
            with open(p, "w", encoding="utf-8") as f:
                f.write("eula=false\n")
            engine_manager.garantir_eula(tmp)
            with open(p, "r", encoding="utf-8") as f:
                self.assertIn("eula=true", f.read())


class TestWorldManager(unittest.TestCase):
    def test_gerar_slug_mundo_acentos_e_colisoes(self):
        self.assertEqual(world_manager.gerar_slug_mundo("Temporada 1"), "temporada_1")
        self.assertEqual(world_manager.gerar_slug_mundo("Épica! São João #2"), "epica_sao_joao_2")
        self.assertEqual(
            world_manager.gerar_slug_mundo("Temporada 1", existentes=["temporada_1", "temporada_1_2"]),
            "temporada_1_3",
        )

    def test_fallback_servidor_legado_sem_mundo_ativo(self):
        class FakeResp:
            def __init__(self, data):
                self._data = data
            def json(self):
                return self._data

        with patch.object(world_manager, "rtdb_request", return_value=FakeResp(None)):
            ativo, mundos = world_manager.obter_mundos_servidor("https://db.firebaseio.com", "SRV_OLD")

        self.assertEqual(ativo, "temporada_1")
        self.assertIn("temporada_1", mundos)
        self.assertTrue(mundos["temporada_1"]["inicializado"])

    def test_bloqueio_troca_quando_online(self):
        class FakeResp:
            def __init__(self, data, code=200):
                self._data = data
                self.status_code = code
            def json(self):
                return self._data

        with patch.object(world_manager, "rtdb_request", return_value=FakeResp({"status": "ONLINE"})):
            ok, msg = world_manager.ativar_mundo_servidor("https://db.firebaseio.com", "SRV1", "temporada_2")

        self.assertFalse(ok)
        self.assertIn("OFFLINE", msg)

    def test_aplicar_config_geracao_properties_e_limpeza_world(self):
        with tempfile.TemporaryDirectory() as tmp:
            for d in ("world", "world_nether", "world_the_end"):
                os.makedirs(os.path.join(tmp, d), exist_ok=True)
            with open(os.path.join(tmp, "server.properties"), "w", encoding="utf-8") as f:
                f.write("motd=MeuServer\npvp=true\nlevel-seed=antiga\n")

            removidas = world_manager.limpar_pastas_mundo_local(tmp)
            self.assertEqual(removidas, 3)
            self.assertFalse(os.path.exists(os.path.join(tmp, "world")))

            cfg = world_manager.criar_registro_mundo_dict(
                nome="Temporada 2",
                seed="123456789",
                level_type="large_biomes",
                generate_structures=False,
                hardcore=True,
                inicializado=False,
            )
            props_path = world_manager.aplicar_config_geracao_properties(tmp, cfg)
            with open(props_path, "r", encoding="utf-8") as f:
                conteudo = f.read()

            self.assertIn("motd=MeuServer", conteudo)
            self.assertIn("pvp=true", conteudo)
            self.assertIn("level-seed=123456789", conteudo)
            self.assertIn("level-type=large_biomes", conteudo)
            self.assertIn("generate-structures=false", conteudo)
            self.assertIn("hardcore=true", conteudo)

    def test_caminhos_remotos_backup_e_mundo_por_temporada(self):
        self.assertEqual(
            backup_manager._remote_backups_dir("ABC123", "temporada_2"),
            "gdrive:Minecraft/Servidores/ABC123/backups/temporada_2",
        )
        self.assertEqual(
            backup_manager._remote_world_dir("ABC123", "temporada_2"),
            "gdrive:Minecraft/Servidores/ABC123/mundos/temporada_2/world",
        )

    def test_criar_servidor_salva_primeiro_mundo_nao_inicializado(self):
        gravados = {}

        class FakeResp:
            def __init__(self, data=None, code=200):
                self._data = data
                self.status_code = code
            def json(self):
                return self._data

        def fake_rtdb(method, path, **kw):
            if method == "GET" and path == "/servidores.json":
                return FakeResp({})
            if method == "PUT" and path.startswith("/servidores/"):
                gravados["servidor"] = kw.get("json")
            return FakeResp({}, 200)

        with patch.object(gestor_banco, "rtdb_request", side_effect=fake_rtdb):
            ok, cod = gestor_banco.criar_servidor(
                "https://db.firebaseio.com",
                "uid_1",
                "MeuSrv",
                "tskey-1",
                "meuduck",
                "duckt",
                "{}",
                "Fabric-26.1.2",
                config_mundo={
                    "nome": "Temporada Zero",
                    "seed": "relayseed",
                    "level_type": "amplified",
                    "generate_structures": True,
                    "hardcore": True,
                },
            )

        self.assertTrue(ok)
        srv = gravados["servidor"]
        self.assertEqual(srv["mundo_ativo"], "temporada_zero")
        m = srv["mundos"]["temporada_zero"]
        self.assertEqual(m["seed"], "relayseed")
        self.assertEqual(m["level_type"], "amplified")
        self.assertTrue(m["hardcore"])
        self.assertFalse(m["inicializado"])


class TestTrocaMotorEBackupV2(unittest.TestCase):
    def test_backup_v2_multi_dimensao_e_metadados_motor(self):
        with tempfile.TemporaryDirectory() as tmp:
            world_dir = os.path.join(tmp, "world")
            nether_dir = os.path.join(tmp, "world_nether", "DIM-1")
            end_dir = os.path.join(tmp, "world_the_end", "DIM1")
            os.makedirs(world_dir, exist_ok=True)
            os.makedirs(nether_dir, exist_ok=True)
            os.makedirs(end_dir, exist_ok=True)

            with open(os.path.join(world_dir, "level.dat"), "wb") as f:
                f.write(b"overworld_ok")
            with open(os.path.join(nether_dir, "r.0.0.mca"), "wb") as f:
                f.write(b"nether_ok")
            with open(os.path.join(end_dir, "r.0.0.mca"), "wb") as f:
                f.write(b"end_ok")

            zip_path = os.path.join(tmp, "world_2026-12-16_20-10.zip")
            manifesto_orig = {"sodium": {"project_id": "sodium", "nome": "Sodium"}}
            ok, _ = backup_manager.criar_zip_mundo(
                world_dir,
                zip_path,
                versao_motor="Paper-1.21.4",
                mundo_id="temporada_1",
                manifesto_conteudo=manifesto_orig,
                motivo="Pré-troca (Paper-1.21.4 → Fabric-1.21.4)",
            )
            self.assertTrue(ok)

            # Simula deleção/alteração local
            shutil.rmtree(os.path.join(tmp, "world_nether"))
            shutil.rmtree(os.path.join(tmp, "world_the_end"))
            with open(os.path.join(world_dir, "level.dat"), "wb") as f:
                f.write(b"alterado")

            ok_ext, msg_ext, meta = backup_manager.extrair_backup_completo(zip_path, world_dir)
            self.assertTrue(ok_ext, msg_ext)
            self.assertEqual(meta["schema"], 2)
            self.assertEqual(meta["versao_motor"], "Paper-1.21.4")
            self.assertEqual(meta["manifesto_conteudo"], manifesto_orig)
            self.assertEqual(sorted(meta["pastas_restauradas"]), ["world", "world_nether", "world_the_end"])
            with open(os.path.join(nether_dir, "r.0.0.mca"), "rb") as f:
                self.assertEqual(f.read(), b"nether_ok")
            with open(os.path.join(end_dir, "r.0.0.mca"), "rb") as f:
                self.assertEqual(f.read(), b"end_ok")

    def test_backup_v1_legado_retrocompativel(self):
        with tempfile.TemporaryDirectory() as tmp:
            world_dir = os.path.join(tmp, "world")
            os.makedirs(world_dir, exist_ok=True)
            zip_v1 = os.path.join(tmp, "world_2026-01-01_10-00.zip")
            with zipfile.ZipFile(zip_v1, "w") as zf:
                zf.writestr("level.dat", b"legado_v1")

            ok, msg, meta = backup_manager.extrair_backup_completo(zip_v1, world_dir)
            self.assertTrue(ok, msg)
            self.assertEqual(meta.get("versao_motor", ""), "")
            with open(os.path.join(world_dir, "level.dat"), "rb") as f:
                self.assertEqual(f.read(), b"legado_v1")

    def test_converter_dimensoes_paper_para_vanilla(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "world"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "world_nether", "DIM-1", "region"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "world_the_end", "DIM1", "region"), exist_ok=True)
            with open(os.path.join(tmp, "world_nether", "DIM-1", "region", "n.mca"), "wb") as f:
                f.write(b"nether_chunk")
            with open(os.path.join(tmp, "world_the_end", "DIM1", "region", "e.mca"), "wb") as f:
                f.write(b"end_chunk")

            ok, msg = world_manager.converter_dimensoes_paper_para_vanilla(tmp)
            self.assertTrue(ok, msg)
            self.assertFalse(os.path.exists(os.path.join(tmp, "world_nether")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "world_the_end")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "world", "DIM-1", "region", "n.mca")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "world", "DIM1", "region", "e.mca")))

    def test_avaliar_risco_troca_motor_cenarios(self):
        r_vf = world_manager.avaliar_risco_troca_motor("Vanilla-1.21.4", "Fabric-1.21.4")
        self.assertEqual(r_vf["nivel"], "seguro")
        self.assertFalse(r_vf["precisa_converter_paper"])

        r_fv = world_manager.avaliar_risco_troca_motor("Fabric-1.21.4", "Vanilla-1.21.4", qtd_mods_manifesto=4)
        self.assertEqual(r_fv["nivel"], "aviso")
        texto_fv = " ".join(r_fv["avisos"]).lower()
        self.assertIn("perda potencial", texto_fv)
        self.assertIn("5 backups", texto_fv)

        r_pf = world_manager.avaliar_risco_troca_motor("Paper-1.21.4", "Fabric-1.21.4")
        self.assertEqual(r_pf["nivel"], "aviso")
        self.assertTrue(r_pf["precisa_converter_paper"])

        r_down = world_manager.avaliar_risco_troca_motor("Fabric-1.21.4", "Fabric-1.21.1")
        self.assertEqual(r_down["nivel"], "perigo")

        r_same = world_manager.avaliar_risco_troca_motor("Fabric-1.21.4", "Fabric-1.21.4")
        self.assertEqual(r_same["nivel"], "mesmo")

    def test_trocar_motor_bloqueia_online_e_restaurar_restaura_motor_e_manifesto(self):
        import mente_coletiva

        with patch.object(mente_coletiva, "obter_dados_cluster", return_value={"status": "ONLINE"}):
            ok, msg = mente_coletiva.trocar_motor_servidor("SRV1", "Fabric-1.21.4")
            self.assertFalse(ok)
            self.assertIn("OFFLINE", msg)

        meta_simulada = {
            "schema": 2,
            "versao_motor": "Fabric-1.21.4",
            "manifesto_conteudo": {"sodium": {"project_id": "sodium"}},
        }
        with (
            patch.object(mente_coletiva, "_obter_rclone_conf_servidor", return_value=("rclone.conf", "")),
            patch.object(mente_coletiva, "obter_mundos_servidor", return_value=("temporada_1", {})),
            patch.object(mente_coletiva, "restaurar_backup", return_value=(True, "Backup restaurado.", meta_simulada)),
            patch.object(mente_coletiva, "atualizar_versao_servidor", return_value=(True, "ok")) as mock_upd_ver,
            patch.object(mente_coletiva, "substituir_manifesto_conteudo", return_value=(True, "ok")) as mock_upd_man,
            patch.object(mente_coletiva, "_limpar_jar_local_servidor") as mock_clean_jar,
        ):
            ok_r, msg_r, meta_r = mente_coletiva.restaurar_backup_servidor("SRV1", "world_2026-12-16_20-10.zip")
            self.assertTrue(ok_r)
            self.assertEqual(meta_r["versao_motor"], "Fabric-1.21.4")
            mock_upd_ver.assert_called_once()
            mock_upd_man.assert_called_once()
            mock_clean_jar.assert_called_once()
            self.assertIn("motor Fabric-1.21.4", msg_r)


if __name__ == "__main__":
    unittest.main()
