<?php
/* Presses Apply on Unraid's page for a container.
 *
 *   echo '{"template": "/file.xml", "values": {"Game Port": "10410"}, "existing": "", "repository": ""}' | php apply.php
 *
 * It fills the form from a template, puts the given values into the fields with these names, and hands all of it to Unraid's
 * own CreateDocker.php, as the browser would. "existing" is the name of the container that is edited, empty for a new one.
 * A value of null takes the field off the form, as Remove does. A field that is not there is an error, and so is an empty one that
 * is required: there the browser does not let anybody press Apply.
 */
$docroot = $_SERVER['DOCUMENT_ROOT'] = '/usr/local/emhttp';
chdir($docroot);
$asked = json_decode(stream_get_contents(STDIN), true);
require_once "$docroot/plugins/dynamix.docker.manager/include/DockerClient.php";
$subnet = DockerUtil::network(DockerUtil::custom());
$form = xmlToVar($asked['template']);

$post = ['contName' => $form['Name'], 'contRepository' => ($asked['repository'] ?? '') ?: $form['Repository'], 'contNetwork' => $form['Network'],
         'existingContainer' => $asked['existing'] ?? '', 'contPrivileged' => $form['Privileged'] == 'true' ? 'on' : 'off', 'TSstatedir' => ''];
foreach (['Registry', 'MyIP', 'MyMAC', 'Shell', 'Support', 'Project', 'ReadMe', 'Overview', 'Category', 'WebUI', 'TemplateURL', 'Icon',
          'ExtraParams', 'PostArgs', 'CPUset', 'DonateText', 'DonateLink', 'Requires', 'Memory'] as $field) $post["cont$field"] = $form[$field] ?? '';
$post['contExtraNetworks'] = preg_split('/[\s,]+/', trim($form['ExtraNetworks'] ?? ''), -1, PREG_SPLIT_NO_EMPTY);
if (preg_match('/^container:(.*)/', $form['Network'], $other)) {
  $post['contNetwork'] = 'container';
  $post['netCONT'] = $other[1];
}
$values = $asked['values'] ?? [];
$names = array_column($form['Config'], 'Name');
if ($unknown = array_diff(array_keys($values), $names)) {
  fwrite(STDERR, 'The form has no field '.implode(', ', $unknown)."\n");
  exit(3);
}
foreach ($form['Config'] as $field) {
  if (array_key_exists($field['Name'], $values)) {
    if ($values[$field['Name']] === null) continue;
    $field['Value'] = $values[$field['Name']];
  }
  if (($field['Required'] ?? '') == 'true' && ($field['Value'] ?? '') === '') {
    fwrite(STDERR, "{$field['Name']} is required and empty, so the browser refuses to Apply\n");
    exit(3);
  }
  // On the host's network the page puts the port that was typed into the target too (prepareConfig).
  if ($field['Type'] == 'Port' && $form['Network'] == 'host') $field['Target'] = $field['Value'];
  foreach (['Type', 'Value', 'Name', 'Target', 'Default', 'Mode', 'Description', 'Display', 'Required', 'Mask'] as $part) $post["conf$part"][] = $field[$part] ?? '';
}
$_POST = $post;
require "$docroot/plugins/dynamix.docker.manager/include/CreateDocker.php";
