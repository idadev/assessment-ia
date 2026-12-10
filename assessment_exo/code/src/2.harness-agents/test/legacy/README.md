# Fixtures des anciens lanceurs

Ces fichiers conservent les parcours historiques et leurs assertions :

- `gitlab_trial.py` : essai manuel d'une MR, export local et suivi ;
- `setup_sandbox.py` : peuplement du projet GitLab de test historique
  `boldcode_io/agent-ai-sandbox`, exercé avec HTTP/Git de test. Le nom du
  projet ne désigne pas un environnement d'exécution isolé ;
- `agent_case.py` / `agent_bench.py` : scénarios déterministes historiques ;
- `.env.example` : exemple fictif de leur ancienne configuration.

Ils ne sont pas des commandes applicatives et ne sont jamais importés par le
daemon. Leur déplacement ne les autorise ni à contacter GitLab/OpenRouter ni à
écrire dans une cible distante. Les tests injectent leurs doubles et utilisent
des répertoires temporaires. Ne pas les utiliser pour lancer ou configurer E3 :
l'application a pour entrée unique `gitlab_agent.py` et utilise `gitlab.toml`.
