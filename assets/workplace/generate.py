"""Generate the original workplace avatar SVGs; Python standard library only."""
from pathlib import Path
import json

HERE = Path(__file__).resolve().parent
# Visual choices are artwork defaults, not claims about employees' appearance or preferences.
PEOPLE = {
    'generic': ('Generic', '#66544d', '#d6a687', '#687888', '#e5ce9f'),
}
STATES = ('idle', 'working', 'walking')

def rect(x, y, w, h, color):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}"/>'

def make(name, hair, skin, coat, accent, state):
    outline = '#283047'
    pale = '#eef2e9'
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 48" role="img" aria-label="{name} workplace avatar">',
             '<style>svg{shape-rendering:crispEdges}.motion{animation:move 1s steps(2,end) infinite}@keyframes move{50%{transform:translateY(1px)}}@media(prefers-reduced-motion:reduce){.motion{animation:none}}</style>',
             '<!-- Original vector pixel art, generated from generate.py. -->',
             rect(7, 43, 18, 2, '#c5c9cc'),
             # dark silhouette and shoes
             rect(10, 29, 12, 12, outline), rect(9, 40, 6, 3, outline), rect(18, 40, 6, 3, outline),
             rect(11, 30, 4, 10, '#394657'), rect(18, 30, 4, 10, '#394657'),
             # body
             rect(8, 19, 16, 13, outline), rect(6, 22, 3, 8, outline), rect(23, 22, 3, 8, outline),
             rect(9, 20, 14, 11, coat), rect(7, 23, 2, 6, coat), rect(23, 23, 2, 6, coat),
             rect(14, 20, 4, 4, pale), rect(15, 24, 2, 5, accent),
             # neck, head and hair
             rect(13, 17, 6, 4, skin), rect(9, 7, 14, 12, outline), rect(10, 8, 12, 10, skin),
             rect(9, 6, 14, 4, hair), rect(8, 8, 3, 5, hair), rect(20, 8, 3, 4, hair),
             rect(11, 5, 10, 2, hair), rect(12, 12, 2, 2, outline), rect(18, 12, 2, 2, outline),
             rect(14, 16, 4, 1, '#8e5b50')]
    if state == 'working':
        parts += ['<g class="motion">', rect(5, 28, 4, 3, skin), rect(23, 28, 4, 3, skin),
                  rect(9, 30, 14, 2, '#d9e7ea'), rect(11, 28, 10, 2, '#8badb7'), '</g>']
    elif state == 'walking':
        parts += ['<g class="motion">', rect(6, 28, 3, 3, skin), rect(23, 28, 3, 3, skin),
                  rect(8, 41, 6, 2, outline), rect(19, 39, 6, 2, outline), '</g>']
    else:
        parts += ['<g class="motion">', rect(6, 28, 3, 3, skin), rect(23, 28, 3, 3, skin), '</g>']
    parts += ['</svg>']
    return '\n'.join(parts) + '\n'

def main():
    avatars = HERE / 'avatars'
    avatars.mkdir(exist_ok=True)
    mapping = {}
    for ident, (name, hair, skin, coat, accent) in PEOPLE.items():
        mapping[ident] = {}
        for state in STATES:
            filename = f'avatars/{ident}-{state}.svg'
            (HERE / filename).write_text(make(name, hair, skin, coat, accent, state), encoding='utf-8')
            mapping[ident][state] = filename
    (HERE / 'manifest.json').write_text(json.dumps({'version': 1, 'avatars': {key: value for key, value in mapping.items() if key != 'generic'}, 'fallback': mapping['generic']}, indent=2) + '\n', encoding='utf-8')

if __name__ == '__main__':
    main()
