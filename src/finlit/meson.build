conf = configuration_data()
conf.set('PYTHON', py_installation.full_path())
conf.set('VERSION', meson.project_version())
conf.set('localedir', localedir)
conf.set('pkgdatadir', pkgdatadir)
conf.set('moduledir', moduledir)
conf.set('app_id', application_id)
conf.set('profile', get_option('profile'))

configure_file(
  input: 'finlit.in',
  output: 'finlit',
  configuration: conf,
  install: true,
  install_dir: bindir,
  install_mode: 'r-xr-xr-x',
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

install_data(finlit_sources, install_dir: moduledir)

subdir('jellyfin')
subdir('library')
subdir('reader')
subdir('annotations')
subdir('dictionary')
subdir('widgets')
