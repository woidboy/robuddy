desktop_file = i18n.merge_file(
  input: configure_file(input: 'robuddy.desktop.in', output: 'robuddy.desktop.in', configuration: conf),
  output: app_id + '.desktop',
  type: 'desktop',
  po_dir: '../po',
  install: true,
  install_dir: datadir / 'applications',
)

metainfo_file = i18n.merge_file(
  input: configure_file(input: 'robuddy.metainfo.xml.in', output: 'robuddy.metainfo.xml.in', configuration: conf),
  output: app_id + '.metainfo.xml',
  po_dir: '../po',
  install: true,
  install_dir: datadir / 'metainfo',
)

schema_file = configure_file(
  input: 'robuddy.gschema.xml.in',
  output: app_id + '.gschema.xml',
  configuration: conf,
  install: true,
  install_dir: datadir / 'glib-2.0' / 'schemas',
)

install_data('icons/hicolor/scalable/apps/robuddy.svg',
  rename: app_id + '.svg',
  install_dir: datadir / 'icons/hicolor/scalable/apps',
)
install_data('icons/hicolor/symbolic/apps/robuddy-symbolic.svg',
  rename: app_id + '-symbolic.svg',
  install_dir: datadir / 'icons/hicolor/symbolic/apps',
)

foreach number : ['1', '2', '3']
  foreach side : ['top', '1', '2', '3', '4', 'bottom']
    install_data('cubes' / number + '-' + side + '.png', install_dir: pkgdatadir / 'cubes')
  endforeach
endforeach

desktop_validate = find_program('desktop-file-validate', required: false)
if desktop_validate.found()
  test('Validate desktop file', desktop_validate, args: [desktop_file])
endif
appstreamcli = find_program('appstreamcli', required: false)
if appstreamcli.found()
  test('Validate metainfo', appstreamcli, args: ['validate', '--no-net', '--explain', metainfo_file])
endif
schema_compiler = find_program('glib-compile-schemas', required: false)
if schema_compiler.found()
  test('Validate schema', schema_compiler, args: ['--strict', '--dry-run', meson.current_build_dir()])
endif
