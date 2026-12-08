package com.onroad.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.onroad.app.data.ModelSummary

/** Cars and bikes the buyer hearted, newest first. Stored on the phone; prices come live from the catalogue. */
@Composable
fun SavedScreen(onBack: () -> Unit, onModel: (String) -> Unit, vm: BrowseVM = hiltViewModel()) {
    val city by vm.prefs.city.collectAsStateWithLifecycle()
    val wish by vm.prefs.wishlist.collectAsStateWithLifecycle()
    var all by remember { mutableStateOf<List<ModelSummary>?>(null) }
    LaunchedEffect(city) {
        all = runCatching { vm.api.explore(city, type = "car") + vm.api.explore(city, type = "bike") }.getOrNull() ?: emptyList()
    }
    val shown = all?.filter { it.id in wish }
    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(4.dp)) {
            IconButton(onBack) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") }
            Column {
                Text("Saved", style = MaterialTheme.typography.headlineMedium)
                Text("${wish.size} saved · prices for $city", color = Mute, style = MaterialTheme.typography.bodySmall)
            }
        }
        when {
            shown == null -> Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                CircularProgressIndicator(color = Ignition)
            }
            shown.isEmpty() -> Column(Modifier.fillMaxSize().padding(28.dp), verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally) {
                LoopingLottie(com.onroad.app.R.raw.lottie_empty_saved, Modifier.size(240.dp))
                Text("Tap the heart on any car or bike to keep it here.", color = Mute)
            }
            else -> LazyColumn(Modifier.fillMaxWidth(), contentPadding = PaddingValues(bottom = 90.dp)) {
                items(shown, key = { it.id }) { m ->
                    ModelCard(m, vm.prefs.img(m.imageUrl, 480), saved = true, onHeart = { vm.prefs.toggleWish(m.id) }) { onModel(m.id) }
                }
            }
        }
    }
}
