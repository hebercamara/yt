# yt

Ferramentas para extrair informações do YouTube. Por enquanto, uma página simples que, a partir do link de um vídeo, mostra:

- **Informações**: título, canal, descrição, visualizações, duração, data de publicação (e curtidas, se usar a API oficial).
- **Transcrição** (legendas), com ou sem tempos, para copiar ou baixar em `.txt`.
- **Áudio** em MP3, M4A ou WAV: o vídeo inteiro ou só um trecho, para fazer cortes (só rodando localmente).
- **Playlists**: baixa o áudio de vários vídeos de uma vez para uma pasta (só rodando localmente).

## Estrutura

```
public/index.html      a página (estática)
functions/main.py      API HTTP (Flask) — vira a Cloud Function "api" no Firebase
functions/yt_service.py  lógica de acesso ao YouTube
app.py                 servidor local (serve public/ + a API + download de áudio)
audio_service.py       download de áudio com yt-dlp (só local)
playlist_service.py    listagem de playlists e fila de downloads (só local)
firebase.json          configuração do Firebase Hosting + Functions
```

## Rodar localmente

Requer Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate        # no Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Abra http://localhost:5000.

Depois de atualizar o código (`git pull`), rode `pip install -r requirements.txt` de novo, porque pode haver dependências novas.

## Áudio e cortes

Depois de buscar um vídeo, aparece o painel **Baixar áudio**:

- Deixe **início** e **fim** vazios para baixar o áudio inteiro.
- Para um corte, digite os tempos (`1:23`, `1:02:03`, `83` ou `1:23.5`) ou passe o mouse sobre uma linha da transcrição e clique em **início** / **fim**. As linhas do trecho ficam destacadas.
- Só o trecho escolhido é baixado (não o vídeo inteiro), então mesmo cortes de vídeos longos saem rápido.
- **WAV** é sem compressão (arquivo grande, bom para editar); **MP3**/**M4A** a 192 kbps.

Usa o [yt-dlp](https://github.com/yt-dlp/yt-dlp). O ffmpeg e o Deno (que o yt-dlp usa para o YouTube) vêm como pacotes Python, então não é preciso instalar nada à parte.

**Se o download parar de funcionar**, quase sempre é porque o YouTube mudou algo e o yt-dlp precisa ser atualizado:

```bash
pip install -U "yt-dlp[default]"
```

## Playlists

Cole o link de uma playlist (qualquer link com `list=`). Aparece a lista de vídeos:

- Marque quais quer baixar, escolha o formato e clique em **Baixar áudios**.
- Os arquivos vão para **`Downloads/YouTube/<nome da playlist>/`**, numerados na ordem da playlist (`01 - Título [id].mp3`). Para usar outra pasta base, defina a variável de ambiente `AUDIO_DIR`.
- Os downloads são feitos um por vez, com progresso por vídeo. Se um falhar (vídeo privado, com restrição de idade etc.), os outros continuam; passe o mouse sobre "erro" para ver o motivo.
- Baixar a mesma playlist de novo **pula** o que já está na pasta, então dá para retomar depois de cancelar ou fechar o programa.
- Clique no título de um vídeo para abri-lo acima (informações, transcrição e cortes).
- **Abrir pasta** abre a pasta no Explorador de Arquivos.

Lembre de só publicar cortes de conteúdo que vocês têm direito de usar (próprio, licenciado ou com autorização do criador).

## Configuração (opcional)

Copie `functions/.env.example` para `functions/.env` e preencha o que quiser:

| Variável | Para quê |
| --- | --- |
| `YOUTUBE_API_KEY` | Usa a [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) para título/descrição/views (mais confiável e traz curtidas). Sem ela, os dados são lidos da página do vídeo. |
| `YT_PROXY_URL` | Proxy HTTP(S) para acessar o YouTube, ex.: `http://user:senha@host:porta`. |
| `WEBSHARE_PROXY_USERNAME` / `WEBSHARE_PROXY_PASSWORD` | Proxies residenciais da [Webshare](https://www.webshare.io/), recomendados pela biblioteca de transcrição. |

O `functions/.env` não vai para o git, mas **é enviado** no deploy do Firebase.

## Publicar no Firebase

Precisa do plano **Blaze** (pago por uso; tem cota gratuita generosa) porque usa Cloud Functions.

```bash
npm install -g firebase-tools
firebase login
firebase use --add                 # escolha/crie o projeto

cd functions
python3.12 -m venv venv            # o nome "venv" é obrigatório para o Firebase
source venv/bin/activate
pip install -r requirements.txt
cd ..

firebase deploy
```

O Firebase Hosting serve `public/` e redireciona `/api/**` para a função `api`.

### ⚠️ Bloqueio do YouTube em servidores na nuvem

O YouTube costuma bloquear requisições vindas de IPs de nuvem (Google Cloud incluso). No Firebase:

- **Informações do vídeo**: configure `YOUTUBE_API_KEY` — a API oficial não é bloqueada.
- **Transcrição**: não existe API oficial para legendas de vídeos de terceiros, então provavelmente vai precisar de um proxy residencial (`WEBSHARE_PROXY_*` ou `YT_PROXY_URL`).

Rodando no seu computador, nada disso é necessário.

## API

Ambas recebem `POST` com JSON `{"url": "<link ou id>"}`.

- `/api/video` → `video_id`, `title`, `channel`, `description`, `view_count`, `like_count`, `published_at`, `duration_seconds`, `thumbnail`, `source`.
- `/api/transcript` (aceita também `"lang": "pt"`) → `video_id`, `language`, `language_code`, `is_generated`, `available`, `segments` (`start`, `duration`, `text`).
