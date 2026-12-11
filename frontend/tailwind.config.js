// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import relucloudPreset from '@relucloud/theme/tailwind-preset'

export default {
  presets: [relucloudPreset],
  content: ['./index.html', './src/**/*.{ts,tsx}', './node_modules/@relucloud/theme/react/src/**/*.{ts,tsx}'],
}
