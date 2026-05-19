blueprint_compiler = find_program('blueprint-compiler')

blueprint_sources = files(
  'window.blp',
  'preferences.blp',
  'login.blp',
  'library.blp',
  'reader.blp',
  'stats.blp',
  'help-overlay.blp',
)

blueprints = custom_target('blueprints',
  input:  blueprint_sources,
  output: '.',
  command: [blueprint_compiler, 'batch-compile', '@OUTPUT@', '@CURRENT_SOURCE_DIR@', '@INPUT@'],
)
