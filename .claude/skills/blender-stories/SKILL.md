---
name: blender-stories
description: Criar e renderizar historias curtas (Shorts 1080x1920) com personagens do Roblox dentro do Blender, de forma automatica - roteiro JSON, cenarios, personagens com rig, animacoes, cameras, legendas, titulo, chamada final e musica. E a versao Blender do motor de videos da Emily (projeto 3d/, skill emily-stories). Use quando o usuario pedir uma historia, episodio, video ou short da Emily/Lokii/Bacon no Blender, quiser importar cenarios e personagens do Roblox Studio para uma historia, ou renderizar no Blender.
---

# Historias da Emily no Blender

Responda em português. Falas, legendas e vozes ficam em inglês, como na série.

Tudo fica em `blender/`:
- `blender/story.py`: o motor, roda dentro do Blender e foi testado no Blender 5.3;
- `blender/assets/characters/<id>/`: os personagens (emily, bacon, ben, fzk, lexi, lokii, sammy);
- `blender/assets/music/<clima>/`: as músicas (tense, funny, happy, sad);
- `blender/assets/sets/<cenario>/`: os cenários exportados do Studio (opcional);
- `blender/series/`: os roteiros.

Ele usa `tools/roblox_import.py` (skill `roblox-blender`) para montar o rig de cada personagem.

## Fluxo
1. **Roteiro:** escreva um JSON no formato de `blender/series/emily-and-lokii/ep1.json` (regras abaixo).
2. **Montar e conferir:**
   `blender -b -P blender/story.py -- blender/series/<serie>/epN.json --stills 2,10,20`
   Gera `blender/out/epN/historia.blend` e alguns PNG. Olhe os quadros antes de renderizar tudo.
3. **Vídeo:** `blender -b -P blender/story.py -- <roteiro> --render` gera `blender/out/epN/historia.mp4`.
   Para um pedaço só: `--trecho 0-5`. No PC o padrão é EEVEE. Sem placa de vídeo, use `--engine CYCLES --samples 16`; para testar rápido, `--res 50`.
4. **Vozes (opcional):** use `--timing jobs/<id>/timing.json` com o job do projeto `3d/` (ElevenLabs). Assim os tempos e os áudios das falas entram no vídeo. Sem esse arquivo, o tempo de cada fala é estimado em 2,6 palavras por segundo e o vídeo sai só com música.

O `.blend` fica com duas cenas:
- `Historia3D` tem tudo animado quadro a quadro: rigs, câmera, sol e céu. Dá para ajustar à mão.
- `Video` tem a edição: a cena 3D, as legendas, o título, a chamada final e as músicas.

## Regras do roteiro (iguais às do motor 3d)
- `cast`: de 2 a 4 personagens do elenco, cada um como `{ "id": "emily", "ref": "emily" }`. `protagonist` é quem narra.
- Cada cena tem:
  - `set`: `school_hallway`, `classroom`, `park`, `street`, `bedroom`, `living_room` ou `kitchen`;
  - `time`: `morning`, `afternoon` ou `night`;
  - `cast` (opcional): 1 ou 2 ids, e o primeiro fica à esquerda;
  - `starts` (opcional): por exemplo `{ "lokii": "entry" }` para o personagem entrar andando;
  - `beats`: as falas.
- Cada beat tem exatamente um de `narrate` ou `say: {who, line}`, mais `shot` e a lista `do`.
- `shot` pode ser `wide`, `medium`, `closeup:<id>`, `over_shoulder:<id>`, `two_shot:<a>,<b>`, `push_in:<id>`, `orbit` ou `shake`.
- Os itens de `do` são `{who, act, face?, at?, item?}`:
  - `act`: `idle`, `walk_to`, `run_to`, `talk`, `wave`, `point`, `shocked`, `laugh`, `cry`, `facepalm`, `jump`, `sit`, `stand_up`, `fall` ou `hug`;
  - `at`: um id do elenco ou uma marca do cenário (`center`, `door`, `entry`, `exit`, `lockers`, `desk`, `board`, `bench`, `tree`...);
  - `item`: `backpack`, `gift`, `phone`, `cake`... ou `none` para largar.
- Para o fim do episódio, use `cta`: `{kind:"subscribe", next:N}` ou `{kind:"choice", question, a, b}`. `episode` é `{series, number, of}`.
- Estilo da série: uma narração da Emily antes de cada fala de personagem, no máximo 2 personagens por cena e de 25 a 40 s por episódio.

## Cenários e personagens do Roblox Studio
- **Cenário:** no Studio, selecione o mapa e use Export Selection. Coloque o `.obj`, o `.mtl` e os `.png` em `blender/assets/sets/<nome>/`. O `<nome>` vira o valor de `set` no roteiro e substitui o cenário feito por código.
  - Crie também um `marks.json` com as posições em studs, copiadas do campo Position das peças no Studio:
    `{"marks": {"center": [x,0,z], "entry": [...], "exit": [...]}, "homes": [[...]x4], "indoor": true, "bounds": {"minX":..,"maxX":..,"maxZ":..}}`
  - O chão precisa estar em y=0 e a câmera fica do lado -Z.
- **Personagem novo:**
  1. Exporte o avatar R15 com Export Selection para `blender/assets/characters/<id>/`.
  2. Crie um `character.json` com `{"id","name","color","model":{"obj":"<arquivo>.obj"}}`. A `color` é a cor da legenda.
  3. O `parts.json` é opcional: sem ele, as partes são reconhecidas pela posição.
  4. Para tirar um acessório (como a coroa da Emily), use `REMOVER` em `tools/roblox_import.py`.

## O que não foi portado do motor 3d
- Expressões desenhadas no rosto (`face`): os modelos usam o rosto da própria skin.
- Boca mexendo, fade entre cenas e redução da música durante as falas.
- Na nuvem não há placa de vídeo, então lá só se testa com Cycles em baixa resolução. O render final é feito no PC.

Antes de dizer que algo visual ficou bom, olhe os quadros gerados com `--stills`.
