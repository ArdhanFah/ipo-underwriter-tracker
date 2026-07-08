import { defineConfig } from 'astro/config';

// https://astro.build/config
export default defineConfig({
  // We can add configurations here if needed
  outDir: './dist',
  server: {
    port: 3000
  }
});
