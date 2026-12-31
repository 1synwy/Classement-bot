# Bot Discord de statistiques vocales

Projet Python 3.12 utilisant discord.py, SQLite/aiosqlite et Pillow.

## Installation Windows

1. Installez Python 3.12 depuis https://www.python.org/downloads/ (cochez « Add Python to PATH »).
2. Ouvrez PowerShell dans le dossier du projet.
3. Créez l’environnement virtuel :
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```
4. Copiez `.env.example` vers `.env` et renseignez :
   ```text
   DISCORD_TOKEN=votre_token
   ```

## Création du bot Discord

Dans le Discord Developer Portal :

1. Cliquez sur **New Application**, puis **Bot**, puis **Reset Token**.
2. Activez les intents **Server Members Intent** et **Message Content Intent**.
3. Dans OAuth2 → URL Generator, sélectionnez `bot`, puis les permissions **Administrator** pour une première installation.
4. Ouvrez l’URL d’autorisation générée et ajoutez le bot à votre serveur.

Pour une restriction minimale, le bot a besoin de lire les salons/états vocaux, envoyer/modifier des messages, joindre les salons, gérer les rôles, envoyer des fichiers et consulter les membres.

## Démarrage

Depuis PowerShell :

```powershell
.\.venv\Scripts\python.exe main.py
```

Ou double-cliquez sur `start.bat`.

## Configuration initiale

1. Lancez `'config` avec un compte Administrateur.
2. Configurez le salon permanent avec `'setleaderboard #classement`.
3. Les boutons persistants sont enregistrés automatiquement.
4. Toutes les commandes utilisent exactement une apostrophe comme préfixe.

## Classement permanent

Les administrateurs et le propriétaire du bot peuvent installer ou déplacer le
classement avec `'lb`, `'lb #salon` ou `'lb #salon day|week|month|all`.
`'lb day|week|month|all` choisit une période dans le salon courant. Utilisez
`'lb refresh` pour forcer une actualisation ou `'lb remove` pour le retirer.
Le classement est actualisé par la tâche existante toutes les 60 secondes et
sa configuration est conservée dans SQLite.

## Personnalisation du profil du bot

Le propriétaire du bot peut ouvrir le panneau avec `'custom`. Il permet de
modifier le nom global, la photo de profil et, si l'API Discord l'autorise pour
votre application, la bannière. Les changements d'image sont prévisualisés et
ne sont appliqués qu'après confirmation. Les restrictions et limites de
fréquence de Discord restent applicables.

## Hébergement 24 h/24

Sur un PC Windows, créez une tâche planifiée configurée pour ouvrir `start.bat` au démarrage avec une session utilisateur active. Pour un serveur Linux/Windows distant, exécutez le bot dans un service système ou via Docker/systemd, avec redémarrage automatique. Ne stockez jamais le token dans le code.

### Mise à jour depuis Discord sur Bot-Hosting

La commande administrateur `'upd` demande le redémarrage du déploiement via l'API Bot-Hosting. Pour que ce redémarrage récupère le code modifié dans VS Code :

1. Publiez le projet dans un dépôt GitHub et reliez ce dépôt à votre déploiement Bot-Hosting.
2. Activez **Pull automatically at every restart** dans les réglages GitHub du déploiement.
3. Dans **Settings → Developer → API keys**, créez une clé limitée au droit `deployments:power`.
4. Ajoutez `BH_API_KEY` et `BH_DEPLOYMENT_ID` aux variables d'environnement secrètes du déploiement Bot-Hosting. Ne publiez jamais la clé API dans GitHub.
5. Après avoir modifié le code dans VS Code, faites un commit et un push vers la branche reliée au déploiement, puis lancez `'upd` dans le serveur Discord.

L'envoi sur GitHub seul ne déploie pas le changement. En cas d'expiration de la requête pendant le redémarrage, vérifiez l'état du déploiement dans le panel avant de relancer la commande.

## Sauvegardes

La base SQLite se trouve dans `data/voice.db`. `'backup` crée une archive ZIP. Les sauvegardes automatiques quotidiennes sont conservées avec les sept plus récentes.

## Cartes de profil de démonstration

```powershell
py scripts/generate_demo_card.py
```
Les trois aperçus sont générés dans `preview/` : membre sans activité, profil normal et pseudonyme/temps extrêmes.

La carte utilise la police variable Inter installée dans `assets/fonts/`. La licence SIL Open Font License est conservée dans `assets/fonts/OFL.txt`.

## Classement personnel

`'rank` et `'rank me` affichent la carte de classement. Utilisez `'rank @membre week` pour consulter un autre membre ou `'rank day`, `'rank week`, `'rank month` et `'rank all` pour choisir directement une période. Les boutons ouvrent les objectifs et l'évolution réelle des positions.

Les snapshots quotidiens sont enregistrés à partir de cette version, en heure de Paris, et ne conservent que les dix premiers de chaque période. Les sessions vocales complètes restent utilisées pour calculer tous les classements. L'historique d'évolution est donc disponible pour un membre uniquement pour les jours où il figurait dans le Top 10; aucun historique antérieur n'est reconstitué.

Pour régénérer les aperçus locaux :

```powershell
py scripts/generate_rank_previews.py
```
