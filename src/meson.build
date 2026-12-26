blueprints = custom_target('blueprints',
  input: files(
    'code_page.blp',
    'connect_page.blp',
    'drive_page.blp',
    'faces_page.blp',
    'lights_page.blp',
    'play_page.blp',
    'resources_dialog.blp',
    'robot_dialog.blp',
    'shortcuts-dialog.blp',
    'window.blp',
  ),
  output: '.',
  command: [
    find_program('blueprint-compiler'), 'batch-compile',
    '@OUTPUT@', '@CURRENT_SOURCE_DIR@', '@INPUT@',
  ],
)

gnome.compile_resources('robuddy', 'robuddy.gresource.xml',
  gresource_bundle: true,
  dependencies: blueprints,
  install: true,
  install_dir: pkgdatadir,
)

configure_file(
  input: 'robuddy.in',
  output: 'robuddy',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)

install_data(
  '__init__.py',
  'blocks.py',
  'code_page.py',
  'connect_page.py',
  'drive_page.py',
  'examples.py',
  'faces_page.py',
  'graphics.py',
  'joystick.py',
  'lights_page.py',
  'main.py',
  'play_page.py',
  'program.py',
  'programs.py',
  'resources.py',
  'resources_dialog.py',
  'robot.py',
  'robot_dialog.py',
  'simulator.py',
  'window.py',
  install_dir: pkgdatadir / 'robuddy',
)
