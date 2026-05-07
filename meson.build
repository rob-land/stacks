project(
  'finlit',
  version: '0.1.0',
  meson_version: '>= 1.0.0',
  license: 'GPL-3.0-or-later',
  default_options: ['warning_level=2', 'werror=false'],
)

i18n   = import('i18n')
gnome  = import('gnome')
python = import('python').find_installation('python3')
if not python.found()
  error('No valid python3 installation found')
endif

application_id = 'land.rob.Finlit'

prefix     = get_option('prefix')
bindir     = prefix / get_option('bindir')
datadir    = prefix / get_option('datadir')
libdir     = prefix / get_option('libdir')
localedir  = prefix / get_option('localedir')
pkgdatadir = datadir / meson.project_name()
moduledir  = python.get_install_dir() / meson.project_name()

# Bare-string substitutions for XML/desktop/launcher .in files.
conf = configuration_data()
conf.set('PYTHON',     python.full_path())
conf.set('APP_ID',     application_id)
conf.set('VERSION',    meson.project_version())
conf.set('PKGDATADIR', pkgdatadir)
conf.set('LOCALEDIR',  localedir)
conf.set('PROFILE',    get_option('profile'))

# Quoted-string substitutions for Python .in files.
py_conf = configuration_data()
py_conf.set('PYTHON',          python.full_path())
py_conf.set_quoted('APP_ID',     application_id)
py_conf.set_quoted('VERSION',    meson.project_version())
py_conf.set_quoted('PKGDATADIR', pkgdatadir)
py_conf.set_quoted('LOCALEDIR',  localedir)
py_conf.set_quoted('PROFILE',    get_option('profile'))

# Build-time dep checks for host installs. The actual runtime floor is
# enforced by the Flatpak manifest (org.gnome.Platform//50, libadwaita
# 1.8+, pygobject 3.54+) — these versions are picked to match Ubuntu
# 24.04 LTS so CI runners can configure successfully. Code-level features
# (e.g. Adw.Spinner from 1.6) only resolve at runtime inside the Flatpak.
dependency('glib-2.0',      version: '>= 2.78')
dependency('gio-2.0',       version: '>= 2.78')
dependency('gtk4',          version: '>= 4.14')
dependency('libadwaita-1',  version: '>= 1.5')
dependency('webkitgtk-6.0', version: '>= 2.44')
dependency('pygobject-3.0', version: '>= 3.48')

subdir('data')
subdir('src')
subdir('po')

gnome.post_install(
  glib_compile_schemas: true,
  gtk_update_icon_cache: true,
  update_desktop_database: true,
)
