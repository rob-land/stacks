configure_file(
  input:        'finlit.in',
  output:       'finlit',
  configuration: conf,
  install:      true,
  install_dir:  bindir,
  install_mode: 'r-xr-xr-x',
)

const_py = configure_file(
  input:         'const.py.in',
  output:        'const.py',
  configuration: py_conf,
)

finlit_sources = [
  '__init__.py',
  'main.py',
  'application.py',
  'window.py',
  'preferences.py',
  'settings.py',
  'logging_setup.py',
]

python.install_sources(finlit_sources + [const_py], subdir: 'finlit')

subdir('jellyfin')
subdir('library')
subdir('reader')
subdir('annotations')
subdir('dictionary')
subdir('widgets')
