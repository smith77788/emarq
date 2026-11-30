# Источники фоновых растров

Файлы ниже — собственные 3D-рендеры, сделанные в Blender 5.3 (Cycles,
CPU) скриптами из `assets/blender/`. Чужих моделей, текстур, логотипов и
сгенерированных нейросетью изображений нет. Лицензия: собственность проекта.

| Файл | Сцена | Размер |
|---|---|---|
| `level-5.jpg` | `assets/blender/scenes/level5.py` — золотой кубок в разлёте монет и мятных камней | 2560×1280 |
| `level-1.jpg` … `level-4.jpg` | `assets/blender/scenes/levels.py` (+ `level1..4.py`) — пять стеклянных колонн-прогресс, мятные ядра до текущего уровня, золотая корона над текущим | 2560×1280 |
| `profit-hero.jpg` / `loss-hero.jpg` | `assets/blender/scenes/result.py` — кубок справа сверху, низ тёмный под сумму; LOSS: обсидиан, холодный свет, без мяты | 1408×1040 |
| `in-market.jpg` | `assets/blender/scenes/in_market.py` — хромированный секундомер, мятная дуга прогресса, стеклянные свечи | 2560×1280 |

Пересборка (нужен Python 3.13):

    pip install bpy==5.3.0 pillow numpy
    python assets/blender/render.py level5            # финал, ~5–10 мин на 4 ядрах
    python assets/blender/render.py level5 --preview  # 1280×640, ~25 с

Свет, камера, материалы и доводка (bloom, растворение левой зоны и краёв в `#0B0E13`)
общие для всей серии: `assets/blender/common.py`, `props.py`, `post.py`.
