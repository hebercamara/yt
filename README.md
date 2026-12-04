# yt

Ferramentas para extrair informações do YouTube. Por enquanto: uma página simples para pegar a **transcrição** (legendas) de um vídeo.

## Como rodar

Requer Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate        # no Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Abra http://localhost:5000, cole o link do vídeo e clique em **Extrair**.

## O que a página faz

- Aceita vários formatos de link (`watch?v=`, `youtu.be/`, `shorts/`, `embed/`, `live/`) ou só o ID do vídeo.
- Escolhe automaticamente a melhor legenda (manual em português → automática em português → inglês → a primeira disponível).
- Permite trocar o idioma entre as legendas disponíveis no vídeo.
- Mostra o texto com tempos (cada tempo é um link para aquele ponto do vídeo) ou como texto corrido.
- Copiar e baixar como `.txt`.

## API

`POST /api/transcript` com JSON `{"url": "<link ou id>", "lang": "pt"}` (`lang` é opcional).

Resposta: `video_id`, `language`, `language_code`, `is_generated`, `available` (legendas disponíveis) e `segments` (`start`, `duration`, `text`).

## Observações

- Só funciona para vídeos que têm legendas (manuais ou automáticas).
- O YouTube costuma bloquear requisições vindas de servidores em nuvem (AWS, GCP, etc.). Rodando no seu computador funciona normalmente; para hospedar online, provavelmente será preciso um proxy.
