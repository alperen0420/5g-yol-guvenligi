const {
  AndroidConfig,
  withAndroidManifest,
  withAppBuildGradle,
  withDangerousMod,
} = require('@expo/config-plugins');
const fs = require('node:fs');
const path = require('node:path');

function escapeXml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&apos;');
}

function configuredCleartextDomains() {
  const domains = new Set(['127.0.0.1']);
  for (const rawValue of [process.env.EXPO_PUBLIC_API_BASE, process.env.EXPO_PUBLIC_APP_URL]) {
    const value = rawValue?.trim();
    if (!value) continue;
    let url;
    try {
      url = new URL(value);
    } catch (_error) {
      throw new Error(`Geçersiz Android HTTP adresi: ${value}`);
    }
    if (url.protocol === 'http:') domains.add(url.hostname);
  }
  return [...domains].filter(Boolean);
}

function withScopedCleartextForFinalVm(config) {
  return withAndroidManifest(config, (result) => {
    const application = AndroidConfig.Manifest.getMainApplicationOrThrow(result.modResults);
    application.$['android:usesCleartextTraffic'] = 'false';
    application.$['android:networkSecurityConfig'] = '@xml/trafik_yz_network_security_config';
    return result;
  });
}

function withNetworkSecurityConfig(config) {
  return withDangerousMod(config, [
    'android',
    async (result) => {
      const xmlDirectory = path.join(
        result.modRequest.platformProjectRoot,
        'app',
        'src',
        'main',
        'res',
        'xml',
      );
      const domainBlocks = configuredCleartextDomains()
        .map((domain) => [
          '  <domain-config cleartextTrafficPermitted="true">',
          `    <domain includeSubdomains="false">${escapeXml(domain)}</domain>`,
          '  </domain-config>',
        ].join('\n'))
        .join('\n');
      const xml = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<network-security-config>',
        '  <base-config cleartextTrafficPermitted="false">',
        '    <trust-anchors>',
        '      <certificates src="system" />',
        '    </trust-anchors>',
        '  </base-config>',
        domainBlocks,
        '</network-security-config>',
        '',
      ].join('\n');
      fs.mkdirSync(xmlDirectory, { recursive: true });
      fs.writeFileSync(path.join(xmlDirectory, 'trafik_yz_network_security_config.xml'), xml);
      return result;
    },
  ]);
}

function withPackagedWebAssets(config) {
  return withDangerousMod(config, [
    'android',
    async (result) => {
      const source = path.join(result.modRequest.projectRoot, 'web');
      const destination = path.join(
        result.modRequest.platformProjectRoot,
        'app',
        'src',
        'main',
        'assets',
        'trafik_yz_web',
      );

      if (!fs.existsSync(path.join(source, 'home.html'))) {
        throw new Error('Paketlenecek Trafik YZ web kaynakları bulunamadı.');
      }

      fs.rmSync(destination, { force: true, recursive: true });
      fs.mkdirSync(destination, { recursive: true });
      fs.cpSync(source, destination, { recursive: true });
      return result;
    },
  ]);
}

function applyOptionalReleaseSigning(input) {
  const marker = '// Trafik YZ optional release signing';
  let source = input;
  if (source.includes(marker)) return source;

  const androidBlock = '\nandroid {';
  if (!source.includes(androidBlock)) {
    throw new Error('Android app build.gradle içinde android bloğu bulunamadı.');
  }
  source = source.replace(
    androidBlock,
    `\n${marker}\n` +
      'def trafikYzReleaseStoreFile = System.getenv("TRAFIK_YZ_RELEASE_STORE_FILE")\n' +
      'def trafikYzReleaseStorePassword = System.getenv("TRAFIK_YZ_RELEASE_STORE_PASSWORD")\n' +
      'def trafikYzReleaseKeyAlias = System.getenv("TRAFIK_YZ_RELEASE_KEY_ALIAS")\n' +
      'def trafikYzReleaseKeyPassword = System.getenv("TRAFIK_YZ_RELEASE_KEY_PASSWORD")\n' +
      'def trafikYzHasReleaseSigning = [trafikYzReleaseStoreFile, trafikYzReleaseStorePassword, trafikYzReleaseKeyAlias, trafikYzReleaseKeyPassword].every { value -> value != null && !value.trim().isEmpty() }\n' +
      androidBlock,
  );

  const signingBlock = /(\n    signingConfigs \{[\s\S]*?)(\n    \})(\n    buildTypes \{)/;
  if (!signingBlock.test(source)) {
    throw new Error('Android signingConfigs bloğu bulunamadı.');
  }
  source = source.replace(
    signingBlock,
    `$1\n        release {\n` +
      `            if (trafikYzHasReleaseSigning) {\n` +
      `                storeFile file(trafikYzReleaseStoreFile)\n` +
      `                storePassword trafikYzReleaseStorePassword\n` +
      `                keyAlias trafikYzReleaseKeyAlias\n` +
      `                keyPassword trafikYzReleaseKeyPassword\n` +
      `            }\n` +
      `        }$2$3`,
  );

  const releaseSigning = /(buildTypes \{[\s\S]*?\n        release \{[\s\S]*?)signingConfig signingConfigs\.debug/;
  if (!releaseSigning.test(source)) {
    throw new Error('Android release signingConfig satırı bulunamadı.');
  }
  source = source.replace(
    releaseSigning,
    '$1signingConfig trafikYzHasReleaseSigning ? signingConfigs.release : signingConfigs.debug',
  );

  return source;
}

function withOptionalReleaseSigning(config) {
  return withAppBuildGradle(config, (result) => {
    result.modResults.contents = applyOptionalReleaseSigning(result.modResults.contents);
    return result;
  });
}

module.exports = function withTrafikYzFinal(config) {
  return withPackagedWebAssets(
    withNetworkSecurityConfig(
      withOptionalReleaseSigning(withScopedCleartextForFinalVm(config)),
    ),
  );
};

module.exports.applyOptionalReleaseSigning = applyOptionalReleaseSigning;
