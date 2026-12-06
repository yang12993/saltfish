<script setup lang="ts">
import { useRouter } from 'vue-router';
import { setUnauthorizedHandler } from './api/client';

const router = useRouter();
setUnauthorizedHandler(() => {
  if (router.currentRoute.value.path !== '/login') {
    router.replace('/login');
  }
});
</script>

<template>
  <router-view />
</template>
