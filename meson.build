project(
  'finlit',
  version: '0.1.0',
  meson_version: '>= 1.0.0',
  default_options: ['warning_level=2', 'werror=false'],
)

i18n = import('i18n')
gnome = import('gnome')
python = import('python')

py_installation = python.find_installation('python3')
if not py_installation.found()
  error('No valid python3 installation found')
endif

application_id = 'io.github.robland.Finlit'
project_name = 'finlit'

prefix = get_option('prefix')
bindir = prefix / get_option('bindir')
datadir = prefix / get_option('datadir')
libdir = prefix / get_option('libdir')
localedir = prefix / get_option('localedir')

pkgdatadir = datadir / project_name
moduledir = py_installation.get_install_dir() / project_name

dependency('glib-2.0', version: '>= 2.78')
dependency('gio-2.0', version: '>= 2.78')
dependency('gtk4', version: '>= 4.14')
dependency('libadwaita-1', version: '>= 1.6')
dependency('webkitgtk-6.0', version: '>= 2.44')
dependency('pygobject-3.0', version: '>= 3.50')

subdir('data')
subdir('src')
subdir('po')

gnome.post_install(
  glib_compile_schemas: true,
  gtk_update_icon_cache: true,
  update_desktop_database: true,
)
