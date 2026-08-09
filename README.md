<div align="center">
  <img src="webfront/public/relay_ico.png" alt="Relay Logo" width="150" />
</div>

# Relay

**Relay** é um sistema inovador para hospedar e gerenciar servidores de Minecraft (ou outros ambientes colaborativos) de forma descentralizada. Ele permite que você e seus amigos se revezem como "host". Quando o host atual sai, o Relay salva o mundo na nuvem de forma segura, e o próximo jogador na fila assume automaticamente, continuando o servidor de onde parou. Tudo isso sem custos, lidando com rede privada (VPN) e sincronização de forma transparente.

O projeto é dividido em um **Aplicativo Desktop (Launcher)** robusto em Python (para gerenciar os arquivos locais, rede e nuvem no Windows) e um **Frontend Web** moderno em Next.js.

## 🚀 Tecnologias Utilizadas

### Backend / Desktop (Python)
Localizado na pasta `src/`, o aplicativo desktop atua como a espinha dorsal de gerência do sistema para o cliente.
- **CustomTkinter & Tkinter:** Utilizados para construir a interface gráfica do launcher.
- **Tailscale:** Utilizado de forma transparente para criar a rede Mesh P2P segura (`network_routing.py`).
- **Rclone:** Ferramenta subjacente responsável pela sincronização pesada de arquivos (`rclone_sync.py`).
- **Banco de Dados (Firebase):** Gerenciamento centralizado de usuários, sessões, fila de hosts e sistema de exclusão mútua ("locks") garantindo que os usuários não sobrescrevam dados uns dos outros (`gestor_banco.py`, `firebase_lock.py`).
- **PyInstaller & Inno Setup:** Usados para converter o código em um executável autossuficiente e gerar um instalador Windows, protegendo chaves locais (`Relay.example.iss`).

### Frontend Web (Next.js)
Localizado na pasta `webfront/`, fornece uma interface baseada em navegador para o ecossistema.
- **Next.js (v15):** Framework web com roteamento rápido e renderização otimizada.
- **React 19:** Utilizado para a interface de usuário.

## 📂 Estrutura do Projeto

```text
Relay/
├── config/              # Arquivos de configuração vitalícios (ex: .env, session.json)
├── src/                 # Código-fonte em Python (Desktop)
│   ├── launcher.py      # Entrypoint (Ponto de entrada do Launcher)
│   ├── gestor_banco.py  # Comunicação com a API/DB (Autenticação, gerenciamento de cargos)
│   ├── mente_coletiva.py# Algoritmos de sincronização cooperativa e ciclo de host
│   ├── rclone_sync.py   # Scripts de controle de cópia via Rclone
│   └── network_routing.py # Comunicação com a interface local do Tailscale
├── webfront/            # Aplicação Web (Next.js)
│   ├── src/             # Componentes, App Router e páginas
│   └── package.json     # Configuração e dependências NPM
└── Relay.example.iss    # Script para o Inno Setup Compiler gerar o .exe final
```

## ⚙️ Como Começar (Desenvolvimento)

### Pré-requisitos
- **Python 3.x**
- **Node.js**
- **Tailscale** (e binários complementares na pasta dependências)

### Aplicativo Desktop
1. Clone o repositório.
2. Certifique-se de preencher as chaves de API necessárias no arquivo `config/.env` (`DB_URL`, `AUTH_TOKEN`, etc.).
3. Instale os pacotes Python exigidos:
   ```bash
   pip install customtkinter pystray Pillow python-dotenv
   ```
4. Inicie o painel:
   ```bash
   python src/launcher.py
   ```

### Aplicação Web
1. Entre no diretório do front:
   ```bash
   cd webfront
   ```
2. Instale as dependências do nó:
   ```bash
   npm install
   ```
3. Rode o ambiente local (acesse `http://localhost:3000`):
   ```bash
   npm run dev
   ```

## 📦 Deploy e Empacotamento
Para gerar uma build de produção voltada a usuários finais:
1. Primeiro gere o executável Python utilizando o PyInstaller.
2. Com o Inno Setup instalado no Windows, abra e compile o arquivo `Relay.example.iss`.
3. O compilador cuidará de juntar os binários do executável, ícones, o instalador silencioso do Tailscale e a cópia cega da pasta de configurações de fábrica, descartando chaves de sessão.
