---
etiqueta: "Python • Next.js"
---
Orquestrador descentralizado em Python que elimina a necessidade de hospedagem paga, criando uma rede P2P cooperativa para servidores multiplayer.

**Engenharia & Arquitetura:**
- **Rede Mesh & Sincronização:** Engenharia de comunicação transparente via túneis seguros do Tailscale, aliada ao Rclone para orquestrar a sincronização pesada de arquivos na nuvem.
- **Desktop & Exclusão Mútua:** Launcher desktop desenvolvido em Python (Tkinter) com sistema rigoroso de concorrência e *locks* via banco de dados em tempo real (Firebase), prevenindo a corrupção de dados entre a troca de "hosts".
- **Ecossistema Multiplataforma:** Pipeline de empacotamento nativo Windows (PyInstaller e Inno Setup) protegendo as chaves de sessão, integrado a um painel de gerenciamento web de alta performance renderizado em Next.js.
