# Résumé – Chapitre 2 : Démarrer avec Claude Code

> Objectif : **installer Claude Code et l'essayer sur un petit projet**. Pas besoin d'application existante : on part d'un dossier vide et Claude Code crée la première version d'une nouvelle appli. Avant ça, on voit à quoi ressemble une session ouverte dans un répertoire de projet, forme de base utilisée dans tout le livre.

---

## 1. Petit vocabulaire

| Terme | Sens |
|---|---|
| **Terminal** | L'application ou la fenêtre qui donne un écran texte (Terminal.app, iTerm2, Windows Terminal, panneau de l'IDE) |
| **Shell** | Le programme qui interprète ce qu'on tape (bash, zsh, PowerShell, fish). Le terminal héberge un shell |
| **Ligne de commande** | L'invite où l'on tape une commande puis Entrée, dans le shell |
| **TUI** (*text user interface*) | Interface plein écran pilotée au clavier dans le terminal. **La session interactive de Claude Code est une TUI** : ligne de statut, zone de saisie, transcript défilant |

« Ouvrir un terminal » = lancer l'appli et arriver à l'invite du shell. « La TUI de Claude Code » = la session interactive plein écran.

---

## 2. Installation

**Voie recommandée : l'installeur natif**, qui **se met à jour tout seul en arrière-plan** (important pour un outil qui change aussi souvent).

```
# macOS, Linux, WSL
curl -fsSL https://claude.ai/install.sh | bash

# Windows PowerShell
irm https://claude.ai/install.ps1 | iex

# Windows CMD
curl -fsSL https://claude.ai/install.cmd -o install.cmd && install.cmd && del install.cmd
```

⚠️ **PowerShell et CMD ne sont pas interchangeables.** Si Windows se plaint de `&&`, vous êtes sans doute dans PowerShell avec la commande CMD ; si `irm` est inconnu, vous êtes dans CMD avec la commande PowerShell. L'invite `PS C:\` indique PowerShell.

L'installeur peut prendre quelques minutes **sans rien afficher** : pas de panique.

**Vérification** dans un nouveau terminal : `claude --version`.
- Si la commande est introuvable, cause la plus fréquente : le répertoire d'installation (en général `~/.local/bin`) **n'est pas dans le PATH**. L'installeur affiche la ligne à ajouter, dans le bon fichier de démarrage selon le shell (`.zshrc` pour zsh ; `.bashrc` ou `.profile` pour bash).
- Si l'installation semble avoir marché mais que quelque chose cloche : **`claude doctor`** vérifie la configuration locale et repère beaucoup de problèmes d'environnement avant qu'on perde du temps à diagnostiquer la mauvaise chose.

> Conseil : si les instructions ont changé ou si ça coince, **demander à une IA** (appli Claude desktop ou site) de guider l'installation pour votre OS et votre shell. Se faire aider par l'IA pour utiliser l'IA est parfaitement respectable.

**Autres méthodes :**
- **Gestionnaires de paquets** : Homebrew (`claude-code` stable, `claude-code@latest` dernière version), WinGet (`Anthropic.ClaudeCode`), paquets Linux via apt, dnf, apk (Debian, Fedora, RHEL, Alpine). Ils s'intègrent aux workflows existants, mais **les mises à jour sont à votre charge** ; l'installation native se met à jour seule.
- **npm** : existe encore mais **n'est plus recommandé**. Le binaire `claude` est désormais natif ; npm était la bonne réponse dans les premières versions.

**Windows natif :** installer **Git for Windows** pour que Claude Code utilise **Bash** comme shell ; sinon, il se rabat sur **PowerShell**. Inutile sous WSL.

---

## 3. Authentification

Lancer `claude` depuis n'importe quel répertoire. Au premier lancement :
1. choix éventuel d'un style de texte pour le terminal ;
2. question : **faites-vous confiance au dossier** dans lequel il tourne ?
3. connexion.

**Deux options :**
- **Compte Claude avec abonnement** (recommandé) : un navigateur s'ouvre, on s'authentifie, on revient au terminal. Les credentials sont **stockés localement** ; pas besoin de se reconnecter à chaque session.
- **Clé d'API** Anthropic en variable d'environnement : possible, mais **ça devient vite cher**. Contrairement au chat où l'on envoie de courts messages, un agent de code envoie **de grosses portions de la base de code à répétition** ; les tokens s'accumulent.

**Crédits API inclus (annoncé au printemps 2026) :** chaque abonnement (Pro, Max, Team, Enterprise) inclura des « crédits » API, consommés quand Claude Code est utilisé avec une clé d'API, avec option de continuer au-delà du quota. Pensé pour l'accès depuis des produits tiers (ex. OpenClaw). Incertain dans la pratique ; l'idéal reste de trouver le bon niveau d'abonnement.

**Niveaux d'abonnement :**
- la plupart commencent en **Pro** ;
- puis passent souvent à **Max 5x** (5× le quota Pro) ou **Max 20x** (20×) ;
- détails sur la page d'abonnements, mise à jour fréquemment. On trouve vite son niveau.

**Il n'y a plus de niveau gratuit.** Alternative : utiliser le harnais Claude Code avec **des modèles open source via Ollama** (voir chapitres suivants et doc Ollama).

Changer de compte en cours de session : **`/logout`** puis **`/login`**.

> Note de facturation : **les longues sessions, les sous-agents et la réflexion étendue consomment le quota plus vite** que le chat. Et la première fois que Claude Code est vraiment utile, il est étonnamment facile de continuer à s'en servir.

---

## 4. Démarrer une session

**Lancer Claude Code depuis le répertoire qui contient le travail :**
```
cd /chemin/vers/projet
claude
```

L'écran d'accueil affiche les informations de session, les conversations récentes de ce répertoire et une invite. **`/help`** liste les commandes.

### 4.1 Optionnel : personnaliser la ligne de statut

Première question en formation : « **Comment as-tu eu cette ligne de statut ?** »

Très simple : **`/statusline`** suivi d'une description en langage naturel, par exemple « affiche le dossier courant, le modèle, la branche, l'état git, l'heure et la météo locale ». Claude Code écrit le petit script et le branche dans `~/.claude/settings.json` (bloc `statusLine` de type `command` pointant vers un script dans `~/.claude/`). Le script vit dans la config perso et **vous suit dans tous les projets**.

- Seul le segment météo a demandé un ajout : indiquer qu'une clé OpenWeather était disponible.
- **Coût :** le script s'exécute **à chaque rafraîchissement** ; tout ce qui est lent ajoute de la latence à toute la session. Branche, modèle et état git viennent de l'état local : peu coûteux.
- On peut demander à Claude Code ce que font habituellement d'autres développeurs pour avoir des idées.

### 4.2 Premières questions en lecture seule

Dans un projet existant, commencer par une **orientation en lecture seule** :
- « Que fait ce projet ? »
- « Où est le point d'entrée principal ? »

Claude Code lit les fichiers au besoin, construit un petit modèle du projet et répond depuis ce contexte. **Pas besoin de coller les fichiers** : première grande différence avec une simple fenêtre de chat.

### 4.3 La boucle de requête

- **Opérations en lecture seule** → reviennent directement.
- **Écritures et commandes shell** → passent par **une porte de permission** avant exécution.

Ce qui frappe d'abord, c'est **tout ce que Claude Code montre** : les lectures de fichiers défilent, les modifications proposées apparaissent avant d'être appliquées, et il **s'arrête pour attendre votre décision** avant une commande shell ou une écriture. **Cette visibilité rend la boucle pilotable** : si ça part dans une mauvaise direction, on interrompt.

> **La touche Échap est votre amie.** Si Claude Code fait quelque chose que vous ne voulez pas, **Échap l'arrête immédiatement**. Bien mieux que d'attendre la fin puis réparer (même s'il est plutôt bon pour annuler les dégâts).

On peut donc poser des questions **sans craindre d'effets involontaires**, et **relire et approuver** les changements avant qu'ils arrivent. (Détails au chapitre 5.)

### 4.4 À quoi servent les infos de l'écran d'accueil ?

Elles affichent les métadonnées de configuration : **répertoire courant (cwd), modèle, branche git et état, shell**. Elles **rendent visibles les hypothèses clés** : si quelque chose se comporte bizarrement plus tard (mauvaise branche, mauvais répertoire, crédits consommés sur le mauvais compte), **c'est le premier point de vérification**.

---

## 5. Lyrics-Trainer : votre première « niche à chien »

**Le besoin :** l'auteur devait mémoriser les paroles d'une chanson pour la chanter. Enfant, sa mémoire était une éponge (il récite encore des pans de Star Trek et, hélas, 50 décimales de pi) ; aujourd'hui, mémoriser demande énormément de répétition. Il voulait un petit outil qui montre **une ligne à la fois**, laisse deviner la suivante, avance, etc. Appli simple, pas destinée à un usage général : **l'exemple type de « niche à chien »** (chapitre 1).

Pour éviter les droits d'auteur : **le Sonnet 18 de Shakespeare** (« Shall I compare thee to a summer's day… »). Plus tard, l'appli évoluera vers une « cabane » utile à d'autres. Les versions par chapitre sont dans le dépôt d'exemples (projet `lyrics-trainer`).

**Démarrage :**
```
mkdir lyrics-trainer
cd lyrics-trainer
claude
```

**Prompt de la première version :**
- appli web mono-page pour mémoriser un texte ligne par ligne ;
- Sonnet 18, une ligne à la fois, bouton **Next**, retour à la première ligne à la fin ;
- **HTML, CSS et JavaScript simples : pas de framework, pas d'étape de build, pas de dépendances** ; un seul `index.html` si ça suffit ;
- simple mais agréable à ouvrir et utiliser tout de suite.

> Aveu : l'auteur a **discuté de ce prompt avec Claude Code** (il a décrit son but et demandé le prompt), d'où son ton un peu « généré par IA ».

**Résultat :** Claude Code a proposé une mini-arborescence, **demandé la permission d'écrire**, et produit une page fonctionnelle : **un seul fichier `index.html`**, avec un compteur de ligne et un retour de la ligne 14 à la ligne 1.

Code volontairement simple :
- le poème dans un tableau `lines` ;
- un index `currentIndex` ;
- une fonction `render()` qui met à jour le texte et le compteur (« Line N of 14 ») ;
- un écouteur de clic qui avance avec un modulo puis rend.

**Ouvrir sans quitter la session :** **`!`** exécute n'importe quelle commande shell, par exemple `! open index.html` sur macOS. Claude Code peut indiquer que Bash s'est terminé sans sortie : normal, le résultat visible est l'ouverture du navigateur.

- Ici, ouvrir le fichier suffit. Plus tard, il faudra **un vrai serveur** (modules, fetch, outillage de framework ou règles de sécurité du navigateur rendent les URL `file://` trompeuses).
- Inconvénient de laisser Claude Code lancer un serveur : **on peut oublier qu'il tourne** (traité plus tard).

**Un petit choix d'UI expliqué spontanément :** `min-height: 4.5rem` sur la ligne réserve de la place pour un retour à la ligne sur petit écran, afin que **le bouton ne saute pas** à chaque clic (évite un décalage de mise en page désagréable). Moment utile : Claude Code n'a pas juste déversé du code, il a signalé **une décision d'UI à laquelle on n'aurait pas pensé**.

**Proposition de suite :** pour un entraîneur de mémorisation, le pattern courant est de **masquer la ligne** et de la réciter avant de la révéler. Choix possibles : cliquer pour révéler, taper pour vérifier, flou progressif.

Réponse de l'auteur : **garder une lecture simple pour l'instant**, la première version doit rester volontairement minimale.

Cette première version **résout le problème sans framework, sans échafaudage, sans serveur**. Petite, personnelle, proportionnée : **une niche à chien. Heureusement, les chiens ne sont pas exigeants.**

---

## À retenir

1. **Installeur natif recommandé** : il se met à jour seul. Gestionnaires de paquets possibles (mises à jour à votre charge) ; npm n'est plus la voie conseillée.
2. **Ne pas confondre PowerShell et CMD** sous Windows ; Git for Windows pour avoir Bash, sinon PowerShell.
3. **`claude --version`** pour vérifier, **PATH** en cause si introuvable, **`claude doctor`** pour diagnostiquer.
4. **S'authentifier avec un abonnement** plutôt qu'une clé d'API (vite coûteuse) ; Pro puis Max 5x ou 20x selon l'usage ; plus de niveau gratuit (alternative Ollama).
5. **Longues sessions, sous-agents et réflexion étendue consomment vite le quota.**
6. **Lancer `claude` depuis le répertoire du travail** ; vérifier cwd, modèle, branche et shell sur l'écran d'accueil.
7. **`/statusline`** se configure en langage naturel ; garder le script rapide.
8. **Commencer par des questions en lecture seule** ; Claude Code lit lui-même les fichiers.
9. **Lecture libre, écritures et commandes soumises à approbation** ; la visibilité rend la boucle pilotable.
10. **Échap arrête immédiatement** ; mieux qu'annuler après coup.
11. **`!commande`** exécute une commande shell sans quitter la session.
12. **Une niche à chien peut rester simple** : un seul fichier, pas de framework ni de build. Refuser les améliorations prématurées est un choix légitime.

*Chapitres suivants : faire monter l'exigence sans transformer une petite appli en système d'entreprise, en découvrant au passage commandes slash, Plan Mode, styles de sortie, etc.*
