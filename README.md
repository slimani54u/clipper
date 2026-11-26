# Clipper — clips TikTok automatiques à partir de YouTube

Tu donnes une liste de youtubeurs. Clipper repère leur dernière vidéo, trouve les moments
les plus forts, les monte en clips verticaux sous-titrés, numérote les séries
(Partie 1/2/3) et les publie sur TikTok à des horaires espacés.

```
Nouvelle vidéo ─▶ Téléchargement ─▶ Transcription mot à mot (Whisper)
     │
     ▼
Sélection : courbe YouTube « moments les plus revus » + IA (Claude)
     │      ➜ coupes sur des fins de phrases, jamais au milieu d'une idée
     │      ➜ histoire trop longue = découpée en Partie 1, 2, 3 (coupure sur un suspense)
     ▼
Montage 9:16 : recadrage qui suit le visage (ou vidéo + fond flou)
     │        sous-titres mot par mot surlignés · accroche 3 s · « PARTIE 1/3 »
     │        carte « LA SUITE → PARTIE 2 » · son normalisé TikTok (-14 LUFS)
     ▼
Validation (page web) ─▶ File de publication (créneaux + aléa, parties dans l'ordre)
     ▼
TikTok (API officielle)
```

---

## 1. Installation (une seule fois)

**Windows** : double-clique sur `installer.bat`.
**Mac / Linux** : `bash installer.sh`

Ça installe ffmpeg, Deno (YouTube l'exige maintenant pour yt-dlp), et les librairies Python
dans un environnement isolé `.venv`.

Puis vérifie :

```
clipper.bat doctor        (Windows)
./clipper.sh doctor       (Mac/Linux)
```

> Dans la suite, remplace `clipper` par `clipper.bat` (Windows) ou `./clipper.sh` (Mac/Linux).

## 2. Configuration

1. **`config.yaml`** : ajoute tes créateurs dans `creators:`. Tous les réglages sont commentés.
2. **`.env`** : colle ta clé `ANTHROPIC_API_KEY` (console.anthropic.com). C'est elle qui rend
   la sélection vraiment bonne. Compte quelques centimes par vidéo.

## 3. Utilisation

| Commande | Ce que ça fait |
|---|---|
| `clipper clip <URL YouTube>` | traite une vidéo précise |
| `clipper clip fichier.mp4 --creator Nom` | traite un fichier local (ex : source fournie par une campagne) |
| `clipper watch` | regarde une fois si les créateurs ont posté |
| `clipper review` | ouvre la page pour regarder les clips |
| `clipper approve --all` ou `approve 4 5` | valide → part dans la file de publication |
| `clipper reject 6` | rejette (et les parties suivantes de la même série) |
| `clipper queue` | affiche la file et les horaires |
| `clipper run` | **mode automatique** : veille + publication en continu |

Résultat dans `output/<date>_<créateur>_<vidéo>/` :
les `.mp4`, `legendes.txt` (légendes prêtes à coller + horaires conseillés) et `clips.json`.

**Démarrage conseillé** : `publish.mode: manual` pendant 1 à 2 semaines. Tu publies à la main
avec `legendes.txt`, tu regardes ce qui marche, tu ajustes les réglages. Ensuite tu passes en automatique.

## 4. Publication automatique sur TikTok

1. Crée une appli sur **developers.tiktok.com** → ajoute *Login Kit* et *Content Posting API*
   (avec *Direct Post*), scopes `user.info.basic` + `video.publish`, et une *Redirect URI*
   (une page https que tu contrôles, même vide).
2. Remplis `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET` et `TIKTOK_REDIRECT_URI` dans `.env`.
3. `clipper tiktok-auth` → autorise, puis colle l'URL de redirection.
4. Dans `config.yaml` : `publish.mode: tiktok`.
5. `clipper run` (laisse tourner, ou lance-le au démarrage du PC / sur un petit serveur).

⚠️ **Tant que TikTok n'a pas audité ton appli, les vidéos sont publiées en PRIVÉ.**
Clipper bascule tout seul en privé. Tu les passes en public dans l'appli TikTok (2 clics).
Pour publier directement en public, il faut demander l'audit dans le portail développeur.
Autre option : passer par un outil de programmation déjà approuvé (Buffer, Publer…) en important
les fichiers de `output/`.

## 5. Les règles pour ne pas se faire couler

- **Uniquement des créateurs qui t'autorisent** (campagnes Content Rewards / Whop, accord écrit).
  Sinon : retraits pour droits d'auteur et compte classé « contenu non original ».
- **3 posts par jour max** sur un compte neuf (déjà réglé). Monte progressivement.
- Garde `require_approval: true` : un mauvais clip coûte plus cher qu'un clip en moins.
- Pas de bots de likes/follows/commentaires, pas d'achat d'abonnés.
- Le créateur est crédité dans chaque légende (`credit:` dans config.yaml).

## 6. Dépannage

| Problème | Solution |
|---|---|
| `Sign in to confirm you're not a bot` | `download.cookies_from_browser: chrome` (ou firefox) |
| yt-dlp n'arrive plus à télécharger | `pip install -U "yt-dlp[default]"` (YouTube change souvent) et vérifie que Deno est installé |
| Transcription lente | `whisper_model: base`, ou `engine: youtube` |
| Pas de courbe « moments les plus revus » | normal sur une vidéo récente ou peu vue : l'IA choisit seule |
| Sous-titres absents | ton ffmpeg n'a pas libass → `clipper doctor` |
| Mauvais cadrage | `render.mode: blur` (vidéo entière + fond flou) |

## 7. Arborescence

```
clipper/
  source.py      YouTube : dernières vidéos, téléchargement, heatmap, sous-titres
  transcribe.py  Whisper mot à mot + découpage en phrases
  selection.py   choix des moments (IA + heatmap), découpe en parties
  render.py      recadrage visage, sous-titres animés, accroche, montage ffmpeg
  schedule.py    créneaux de publication
  tiktok.py      OAuth + Content Posting API
  pipeline.py    orchestration, validation, page de revue
  cli.py         commandes
tests/           tests hors-ligne (IA et API TikTok simulées)
```
