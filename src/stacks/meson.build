configure_file(
  input:        'stacks.in',
  output:       'stacks',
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

stacks_sources = [
  '__init__.py',
  'main.py',
  'application.py',
  'async_utils.py',
  'window.py',
  'preferences.py',
  'settings.py',
  'logging_setup.py',
]

python.install_sources(stacks_sources + [const_py], subdir: 'stacks')

subdir('jellyfin')
subdir('library')
subdir('reader')
subdir('annotations')
subdir('dictionary')
subdir('widgets')
