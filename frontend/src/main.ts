import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import './styles.css'
import './product.css'
import './beautiful.css'
import { dialog } from './dialog'

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.directive('dialog', dialog)
app.mount('#app')
