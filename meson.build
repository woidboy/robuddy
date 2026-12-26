project('robuddy',
  version: '0.2.0',
  license: 'GPL-3.0-or-later',
  meson_version: '>= 1.0.0',
)

app_id = 'io.github.woidboy.Robuddy'

gnome = import('gnome')
i18n = import('i18n')
python = import('python').find_installation('python3', modules: ['gi', 'pycozmo', 'numpy', 'PIL', 'soundfile'])

dependency('gtk4', version: '>= 4.20')
dependency('libadwaita-1', version: '>= 1.8')

prefix = get_option('prefix')
datadir = prefix / get_option('datadir')
pkgdatadir = datadir / meson.project_name()
localedir = prefix / get_option('localedir')

conf = configuration_data({
  'APP_ID': app_id,
  'VERSION': meson.project_version(),
  'PYTHON': python.full_path(),
  'PKGDATADIR': pkgdatadir,
  'LOCALEDIR': localedir,
})

subdir('data')
subdir('src')
subdir('third_party/blockly')
subdir('third_party/yunet')
subdir('po')

gnome.post_install(
  glib_compile_schemas: true,
  gtk_update_icon_cache: true,
  update_desktop_database: true,
)
