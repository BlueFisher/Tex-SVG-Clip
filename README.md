# svgtex

svgtex converts LaTeX math into vector SVGs. Preview formulas in Jupyter or
copy them to the Windows clipboard for pasting into Word, PowerPoint, or
Illustrator. Rendering requires TeX Live with `latex` and `dvisvgm` on `PATH`.

## Examples

### Preview a formula in Jupyter

In [svgtex.ipynb](svgtex.ipynb), enter a formula such as
`\frac{a}{b}`, `\sqrt{x^2+y^2}`, or `\int_0^1 x^2\,dx` and run the
formula cell. The preview uses the original size.

### Copy at half size

In the notebook's copy cell, set the scale and run the cell.

```python
copy_file_to_clipboard(preview_path, scale=0.5)
```

Use `scale=1.0` for the original size or `scale=1.5` for 150% size.
After changing the scale, rerun the copy cell.

### Render and copy from Python

```python
from svgtex_core import render_formula
from windows_clipboard import copy_file_to_clipboard

path, _ = render_formula(r"\sqrt{x^2+y^2}")
copy_file_to_clipboard(path)
```
