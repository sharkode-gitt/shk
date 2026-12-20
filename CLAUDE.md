# Projeto: histórias da Emily (Roblox) no Blender

O usuário é brasileiro: **responda em português**. As falas, legendas e vozes dos vídeos ficam em inglês.

## O que já existe (não refazer)
- `tools/roblox_import.py`: importa skins do Roblox (OBJ/FBX do Roblox Studio) para o Blender, monta o rig R15/R6 com os nomes do Roblox, prende os acessórios e põe vários personagens lado a lado. A lista `REMOVER` tira acessórios; a coroa da Emily (`Handle2`) já está nela. Skill: `roblox-blender`.
- `blender/story.py`: motor de histórias no Blender, portado do motor 3D da Emily (pasta `3d/` no branch `feat/engine`, skill `emily-stories`). Ele lê um roteiro JSON, monta os cenários e os personagens com rig, anima (andar, falar, acenar...), cria as câmeras e os cortes, coloca legendas, título, chamada final e música, e gera um MP4 de 1080x1920. Skill: `blender-stories`.
- `blender/assets/`: os personagens (emily, bacon, ben, fzk, lexi, lokii, sammy), as músicas e a fonte. `blender/series/emily-and-lokii/`: os roteiros dos 4 episódios.
- Testado com Blender 5.3: os episódios 1 e 4 são montados, os quadros renderizam e um trecho de MP4 sai com som (veja `blender/preview-ep*.png`).

## Comandos
```
blender -b -P blender/story.py -- blender/series/emily-and-lokii/ep1.json --stills 2,10,20   # conferir quadros
blender -b -P blender/story.py -- blender/series/emily-and-lokii/ep1.json --render           # MP4 em blender/out/ep1/
```
Opções: `--trecho 0-5`, `--engine CYCLES --samples 16`, `--res 50` e `--timing <timing.json do projeto 3d>` para as vozes.
Na nuvem não há placa de vídeo, então use `pip install bpy` em um venv e Cycles em baixa resolução só para testar.

## O motor que deu certo (fica no PC do usuário, ainda não está no repositório)
- Os 9 vídeos que deram certo foram feitos com o motor em `D:\Claude\teste novo in this town\town-story-engine-run` ("In This Town"),
  seguindo as regras de `D:\Claude\roblox studio video\REGRAS_SEM_MOTOR.md`. Não vieram de uma skill pronta.
- **Esta é a referência principal.** Quando esses arquivos estiverem acessíveis (copiados para o repositório ou com o PC conectado
  por Remote Control), estude-os e alinhe o `blender/story.py` a eles: regras, formato dos roteiros, cenários e estilo.
  O `blender/story.py` atual foi portado do motor `3d/` do branch `feat/engine`, não desse motor.

## Pendências
- As skills `roblox-studio-short-v2`, `roblox-video-skin` e `rea-video` ficam no PC do usuário e não estão neste repositório. Se ele as copiar para `.claude/skills/`, compare com o `blender/story.py`.
- Sem vozes (só entram com `--timing`), sem expressões no rosto, sem boca mexendo e sem fade entre cenas.
- O render completo em resolução cheia ainda não foi feito; ele deve rodar no PC, com EEVEE.

Antes de dizer que algo visual ficou bom, olhe os quadros gerados.
