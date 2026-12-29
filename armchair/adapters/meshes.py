"""Bundled UR visual meshes, expressed in the simulator's DH frames."""
from functools import lru_cache
from pathlib import Path

import numpy as np

from armchair.domain.robots import MODELS

# armchair/adapters/ -> project root from source, the bundle folder in the EXE.
FOLDER = Path(__file__).resolve().parents[2] / 'assets' / 'robots'


@lru_cache(maxsize=len(MODELS))
def load_robot_mesh(model):
    """Seven immutable links, each (vertices, normals, colors, shading)."""
    if model not in MODELS:
        raise ValueError(f'Unknown robot model: {model}')
    links = []
    with np.load(FOLDER / f"{model.lower().replace(' ', '')}.npz", allow_pickle=False) as archive:
        for index in range(7):
            arrays = tuple(archive[f'{name}_{index}'] for name in ('vertices', 'normals', 'colors', 'shading'))
            for array in arrays:
                array.setflags(write=False)
            links.append(arrays)
    return tuple(links)
