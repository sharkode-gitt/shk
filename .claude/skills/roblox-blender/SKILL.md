---
name: roblox-blender
description: Importar skins/personagens do Roblox (OBJ ou FBX exportados do Roblox Studio) para o Blender com rig R15/R6 pronto para animar, varios personagens na mesma cena, e exportar a animacao de volta para o Roblox. Use quando o usuario falar de animacao de Roblox no Blender, skins, avatares, rig R15/R6, acessorios ou cena com varios personagens do Roblox.
---

# Roblox no Blender

O importador é `tools/roblox_import.py`. Ele já foi testado com Blender 5.3 (`characters/hero/emily.obj`).

## 1. Exportar do Roblox Studio
- Coloque o avatar no workspace (R15 ou R6), selecione o Model e use **Export Selection** para gerar o `.obj`, o `.mtl` e os `.png`.
- Deixe o personagem na orientação padrão (olhando para a frente). No R15 a direção é detectada pelos pés; no R6 assume a orientação padrão do Studio.
- Salve cada personagem em uma subpasta de `characters/`, por exemplo `characters/<nome>/`, com as texturas junto.

## 2. Importar todos de uma vez
```bash
blender --background --python tools/roblox_import.py -- characters cena.blend
```
Ou, dentro do Blender: abra o script no Text Editor, ajuste `PASTA` e clique em Run Script.

Para cada `.obj`/`.fbx` encontrado, o script:
- reconhece as 15 partes (R15) ou 6 partes (R6) pela posição e as renomeia com os nomes do Roblox (`Head`, `UpperTorso`, `LeftUpperArm`...);
- cria um rig `<nome>_Rig` com `HumanoidRootPart -> LowerTorso -> ...`, com os ossos nos encaixes entre as partes;
- prende os acessórios (`Handle*`): o que fica acima da cabeça (cabelo, chapéu) vai para `Head` e o resto para a parte com que mais se sobrepõe;
- junta tudo em uma malha com modificador Armature, vira o personagem para `-Y`, põe os pés no chão e o coloca em uma collection própria, ao lado dos outros (`ESPACO`);
- se o arquivo já tiver uma armature (FBX com rig), só posiciona o personagem.

Para tirar um acessório (ex.: a coroa da emily), coloque o grupo do OBJ em `REMOVER` no topo do script: `REMOVER = {"emily": ["Handle2"]}`. Os nomes dos grupos aparecem nas linhas `g ...` do `.obj`. O arquivo original não é alterado.

Um arquivo com outra quantidade de partes é importado sem rig, e um aviso aparece no console.

## 3. Animar
- Selecione `<nome>_Rig`, entre em Pose Mode e anime com keyframes. Use rotação nas juntas; a posição só no `HumanoidRootPart`/`LowerTorso`.
- Para vários personagens, anime cada rig separadamente. O NLA/Action Editor permite reaproveitar a mesma action entre rigs, porque os nomes dos ossos são iguais.

## 4. Levar para o Roblox
- Exporte o rig com a malha em **File > Export > FBX** (Armature + Mesh, "Add Leaf Bones" desligado e "Bake Animation" ligado).
- No Studio, use **Avatar > Import 3D** ou o Animation Editor ("Import from FBX") no rig R15 e publique a animação.

## Problemas comuns
- Textura rosa: os `.png` não estão na mesma pasta do `.mtl`.
- Lados trocados ou personagem de costas no R6: gire 180° em Z no Object Mode e aplique (Ctrl+A).
- O aviso `map_Ka not supported` do importador OBJ é normal e pode ser ignorado.

## Histórias completas
Para um vídeo inteiro (roteiro, cenários, câmeras, legendas e MP4), use a skill **blender-stories** (`blender/story.py`).
