---
name: docker
description: Manages containers, images, networks and Compose stacks with docker and docker compose v2. Use when the user wants to build, run, inspect, debug or clean up containers or Compose services.
metadata:
  pinpals:
    emoji: "\U0001F433"
    requires:
      bins:
        - docker
    install:
      - kind: brew
        package: docker
      - kind: winget
        package: Docker.DockerDesktop
---

# Docker Skill

You have access to `docker` and `docker compose`. Use them for all container operations.

## Ask the user first

These `docker` commands stop, delete or publish something. Before you run one, say what it will remove or send and wait for the user's yes: `stop`, `rm`, `rmi`, `push`, `compose down`, `compose down -v`, `system prune`. `compose down -v` also deletes the stack's volumes and their data, so say so.

## Never wait on a command

A command that follows output or needs a terminal stalls the chat. Do not run `docker logs -f`, `compose logs -f` or `exec -it`: read logs with `--tail`, and run one command at a time with `docker exec <container> <command>`. Start Compose with `up -d`, never a bare `up`.

## Container Management
- `docker ps` -- List running containers
- `docker ps -a` -- List all containers (including stopped)
- `docker run -d --name <name> <image>` -- Run a container in detached mode
- `docker stop <container>` -- Stop a container (ask first)
- `docker rm <container>` -- Remove a container (ask first)
- `docker logs --tail 200 <container>` -- View the latest container logs
- `docker exec <container> <command>` -- Run one command in a running container

## Image Management
- `docker images` -- List local images
- `docker build -t <tag> .` -- Build image from Dockerfile
- `docker pull <image>` -- Pull an image
- `docker push <image>` -- Push an image to registry (ask first)
- `docker rmi <image>` -- Remove an image (ask first)

## Docker Compose
- `docker compose up -d` -- Start all services in background
- `docker compose down` -- Stop and remove all services (ask first)
- `docker compose logs --tail 200` -- Latest logs for all services
- `docker compose ps` -- List compose service status
- `docker compose build` -- Rebuild all services
- `docker compose exec -T <service> <command>` -- Run one command in a service

## Networking
- `docker network ls` -- List networks
- `docker network create <name>` -- Create a network
- `docker network inspect <name>` -- Inspect network details

## Guidelines
- Always use `docker compose` (v2) not `docker-compose` (v1 deprecated)
- Check `docker info` if commands fail -- Docker Desktop may not be running
- Use `--rm` flag for one-off containers to auto-cleanup
- Prefer named volumes over bind mounts for data persistence
