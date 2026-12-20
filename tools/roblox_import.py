"""Importa skins do Roblox (OBJ/FBX exportados pelo Roblox Studio) para o Blender,
monta um rig R15 ou R6 em cada personagem e coloca todos lado a lado na cena.

Uso (terminal):
    blender --background --python tools/roblox_import.py -- characters saida.blend
Uso (dentro do Blender): abra este arquivo no Text Editor, ajuste PASTA e clique em Run Script.

Cada arquivo .obj/.fbx encontrado (em qualquer subpasta) vira um personagem:
  - partes do corpo renomeadas para os nomes do Roblox (Head, UpperTorso, LeftHand...)
  - armature com HumanoidRootPart -> LowerTorso -> ... (nomes iguais aos do Roblox)
  - acessorios (objetos "Handle*") presos ao osso mais proximo
  - personagem virado para a frente (-Y), pés no chão, em sua propria collection
"""
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

PASTA = "//characters"   # usado quando roda dentro do Blender ("//" = pasta do .blend)
ESPACO = 2.0             # distancia entre um personagem e outro
# acessorios que nao devem entrar, por personagem (nome do arquivo sem extensao -> grupos do OBJ)
REMOVER = {"emily": ["Handle2"]}  # Handle2 = coroa

R15_PAIS = {
    "LowerTorso": "HumanoidRootPart", "UpperTorso": "LowerTorso", "Head": "UpperTorso",
    "LeftUpperArm": "UpperTorso", "LeftLowerArm": "LeftUpperArm", "LeftHand": "LeftLowerArm",
    "RightUpperArm": "UpperTorso", "RightLowerArm": "RightUpperArm", "RightHand": "RightLowerArm",
    "LeftUpperLeg": "LowerTorso", "LeftLowerLeg": "LeftUpperLeg", "LeftFoot": "LeftLowerLeg",
    "RightUpperLeg": "LowerTorso", "RightLowerLeg": "RightUpperLeg", "RightFoot": "RightLowerLeg",
}
R6_PAIS = {"Torso": "HumanoidRootPart", "Head": "Torso", "Left Arm": "Torso",
           "Right Arm": "Torso", "Left Leg": "Torso", "Right Leg": "Torso"}


def bbox(obj):
    pts = [obj.matrix_world @ v.co for v in obj.data.vertices]
    return (Vector(tuple(min(p[i] for p in pts) for i in range(3))),
            Vector(tuple(max(p[i] for p in pts) for i in range(3))))


def centro(b):
    return (b[0] + b[1]) / 2


def junta(a, b):
    """Ponto de encaixe entre duas partes: centro da sobreposicao das caixas (ou do vao entre elas)."""
    return Vector(tuple((max(a[0][i], b[0][i]) + min(a[1][i], b[1][i])) / 2 for i in range(3)))


def importar(arquivo):
    antes = set(bpy.data.objects)
    if arquivo.suffix.lower() == ".obj":
        bpy.ops.wm.obj_import(filepath=str(arquivo), use_split_groups=True, use_split_objects=True)
    else:
        bpy.ops.import_scene.fbx(filepath=str(arquivo))
    return [o for o in bpy.data.objects if o not in antes]


def classificar(partes):
    """Descobre qual parte e qual (R15 = 15 partes, R6 = 6) e para onde o personagem olha."""
    c = {o: centro(bbox(o)) for o in partes}
    meio = sum(c.values(), Vector()) / len(c)
    # eixo lateral = onde as partes se espalham mais (bracos abertos para os lados)
    lat = 0 if max(abs(v.x - meio.x) for v in c.values()) >= max(abs(v.y - meio.y) for v in c.values()) else 1
    frente_eixo = 1 - lat
    por_dist = sorted(partes, key=lambda o: abs(c[o][lat] - meio[lat]))
    n_meio = 3 if len(partes) == 15 else 2
    centrais = sorted(por_dist[:n_meio], key=lambda o: c[o].z)
    lados = [[o for o in por_dist[n_meio:] if c[o][lat] > meio[lat]],
             [o for o in por_dist[n_meio:] if c[o][lat] <= meio[lat]]]

    frente = Vector((0, 0, 0))
    if len(partes) == 15:
        # o pe aponta para a frente: (centro do pe - centro da canela) mostra a direcao
        perna = sorted(sorted(lados[0], key=lambda o: abs(c[o][lat] - meio[lat]))[:3], key=lambda o: c[o].z)
        sinal = 1 if c[perna[0]][frente_eixo] > c[perna[1]][frente_eixo] else -1
        frente[frente_eixo] = sinal
    else:
        frente.y = 1  # R6 sem pe: usa a orientacao padrao do Roblox Studio (olhando para -Z do OBJ)
    direita = frente.cross(Vector((0, 0, 1)))

    nomes = {}
    if len(partes) == 15:
        nomes.update(zip(centrais, ["LowerTorso", "UpperTorso", "Head"]))
    else:
        nomes.update(zip(centrais, ["Torso", "Head"]))
    for lado in lados:
        lado_nome = "Right" if (c[lado[0]] - meio).dot(direita) > 0 else "Left"
        ordem = sorted(lado, key=lambda o: abs(c[o][lat] - meio[lat]))
        if len(partes) == 15:
            perna, braco = ordem[:3], ordem[3:]
            for grupo, sufixos in ((perna, ["Foot", "LowerLeg", "UpperLeg"]), (braco, ["Hand", "LowerArm", "UpperArm"])):
                for o, s in zip(sorted(grupo, key=lambda o: c[o].z), sufixos):
                    nomes[o] = lado_nome + s
        else:
            nomes[ordem[0]] = lado_nome + " Leg"
            nomes[ordem[1]] = lado_nome + " Arm"
    return nomes, frente


def endireitar(objs, frente, olhar=Vector((0, -1, 0))):
    """Gira para o personagem olhar para `olhar` (padrao -Y, a frente no Blender) e poe os pes no chao em x=y=0."""
    giro = Matrix.Rotation(math.atan2(olhar.y, olhar.x) - math.atan2(frente.y, frente.x), 4, "Z") if frente.length else Matrix()
    for o in objs:
        o.data.transform(giro @ o.matrix_world)
        o.matrix_world = Matrix()
    caixas = [bbox(o) for o in objs]
    mn = Vector(tuple(min(b[0][i] for b in caixas) for i in range(3)))
    mx = Vector(tuple(max(b[1][i] for b in caixas) for i in range(3)))
    desloc = Matrix.Translation(-Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z)))
    for o in objs:
        o.data.transform(desloc)
    return mx.x - mn.x


def montar_rig(nome, partes, acessorios, colecao, vertical=False, presos=None):
    """vertical=True: todos os ossos apontam para cima, assim os eixos locais de cada osso sao os eixos do mundo
    (usado pelo motor de historias). `presos`: {acessorio: parte} vindo do parts.json, no lugar da adivinhacao."""
    pais = R15_PAIS if "LowerTorso" in partes else R6_PAIS
    raiz_parte = "LowerTorso" if pais is R15_PAIS else "Torso"
    cx = {n: bbox(o) for n, o in partes.items()}

    arm_data = bpy.data.armatures.new(nome + "_Rig")
    rig = bpy.data.objects.new(nome + "_Rig", arm_data)
    colecao.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    ossos = {}
    raiz = arm_data.edit_bones.new("HumanoidRootPart")
    raiz.head = centro(cx[raiz_parte])
    raiz.tail = raiz.head + Vector((0, 0.6, 0))  # osso deitado, como no rig do Roblox
    ossos["HumanoidRootPart"] = raiz
    for parte in pais:  # dicionario ja esta em ordem pai -> filho
        b = cx[parte]
        cabeca = centro(b) if parte == raiz_parte else junta(b, cx[pais[parte]])
        filhos = [f for f, p in pais.items() if p == parte]
        cauda = junta(b, cx[filhos[0]]) if filhos and parte != raiz_parte else None
        if parte == raiz_parte:
            cima = [f for f in filhos if f in ("UpperTorso", "Head")][0]
            cauda = junta(b, cx[cima])
        if cauda is None or (cauda - cabeca).length < 0.05:
            cauda = 2 * centro(b) - cabeca
        if (cauda - cabeca).length < 0.05:
            cauda = cabeca + Vector((0, 0, 0.3))
        if vertical:
            cauda = cabeca + Vector((0, 0, 0.5))
        osso = arm_data.edit_bones.new(parte)
        osso.head, osso.tail = cabeca, cauda
        osso.parent = ossos[pais[parte]]
        ossos[parte] = osso
    bpy.ops.object.mode_set(mode="OBJECT")

    # cada parte e 100% do seu osso; acessorio vai para a parte com que mais se sobrepoe (cabelo/chapeu -> Head)
    def volume_comum(a, b):
        v = 1.0
        for i in range(3):
            v *= max(0.0, min(a[1][i], b[1][i]) - max(a[0][i], b[0][i]))
        return v

    alvo = {o: n for n, o in partes.items()}
    for acc in acessorios:
        b = bbox(acc)
        if presos and presos.get(acc) in cx:
            alvo[acc] = presos[acc]
        elif b[1].z > cx["Head"][1].z - 0.1:
            alvo[acc] = "Head"
        else:
            alvo[acc] = max(cx, key=lambda n: volume_comum(b, cx[n]))
    for o, osso in alvo.items():
        o.vertex_groups.new(name=osso).add(range(len(o.data.vertices)), 1.0, "REPLACE")

    # junta tudo em uma malha so, presa ao rig (facil de animar e exportar em FBX)
    bpy.ops.object.select_all(action="DESELECT")
    for o in alvo:
        o.select_set(True)
    corpo = partes[raiz_parte]
    bpy.context.view_layer.objects.active = corpo
    bpy.ops.object.join()
    corpo.name = corpo.data.name = nome
    corpo.parent = rig
    corpo.modifiers.new("Armature", "ARMATURE").object = rig
    return rig


def importar_personagem(arquivo, x):
    nome = arquivo.stem
    colecao = bpy.data.collections.new(nome)
    bpy.context.scene.collection.children.link(colecao)
    novos = importar(arquivo)
    for o in novos:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        colecao.objects.link(o)

    if any(o.type == "ARMATURE" for o in novos):
        print(f"[roblox] {nome}: ja veio com rig, so posicionei")
        raizes = [o for o in novos if o.parent is None]
        for o in raizes:
            o.location.x += x
        return 3.0

    malhas = [o for o in novos if o.type == "MESH"]
    for o in [o for o in malhas if o.name.split(".")[0] in REMOVER.get(nome, [])]:
        malhas.remove(o)
        bpy.data.objects.remove(o)
    acessorios = [o for o in malhas if o.name.startswith("Handle")]
    corpo = [o for o in malhas if o not in acessorios]
    if len(corpo) not in (6, 15):
        print(f"[roblox] {nome}: {len(corpo)} partes (nao e R15 nem R6) - importei sem rig")
        largura = endireitar(malhas, Vector())
        for o in malhas:
            o.location.x = x + largura / 2
        return largura

    nomes, frente = classificar(corpo)
    largura = endireitar(malhas, frente)
    for o, n in nomes.items():
        o.name = n
    rig = montar_rig(nome, {n: o for o, n in nomes.items()}, acessorios, colecao)
    rig.location.x = x + largura / 2
    print(f"[roblox] {nome}: rig {'R15' if len(corpo) == 15 else 'R6'}, {len(acessorios)} acessorio(s)")
    return largura


def importar_pasta(pasta):
    pasta = Path(bpy.path.abspath(str(pasta)))
    arquivos = sorted(p for p in pasta.rglob("*") if p.suffix.lower() in (".obj", ".fbx"))
    if not arquivos:
        print(f"[roblox] nenhum .obj/.fbx em {pasta}")
    x = 0.0
    for arq in arquivos:
        x += importar_personagem(arq, x) + ESPACO
    return arquivos


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if args:  # modo terminal: comeca de uma cena vazia
        bpy.ops.wm.read_factory_settings(use_empty=True)
    importar_pasta(args[0] if args else PASTA)
    if len(args) > 1:
        bpy.ops.wm.save_as_mainfile(filepath=str(Path(args[1]).resolve()))
        print(f"[roblox] salvo em {args[1]}")
