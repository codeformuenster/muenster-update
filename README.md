# muenster-update

(previously muenster-jetzt)

## Deployment

We use GitHub Actions to build and push the application container images to Docker Hub ([frontend](https://hub.docker.com/r/codeformuenster/muenster-update/frontend), [backend](https://hub.docker.com/r/codeformuenster/muenster-update/api)). The rest of the deployment is handeled on a kubernetes cluster ([Kustomization files](./deployment/)).

Deployments live at https://staging.muenster-update.de ([Staging API](https://api.staging.muenster-update.de/)) and https://muenster-update.de ([Production API](https://api.muenster-update.de/)).

### Staging deployment

Staging follows the `main` branch.

### Production deployment

The production should run the lastest git tag.

## Development

See [backend/README.md](./backend/README.md) and [frontend/README.md](./frontend/README.md) for local development setup.
