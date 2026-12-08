package com.onroad.app.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.ui.graphics.Color
import androidx.compose.material.icons.outlined.FavoriteBorder
import androidx.compose.material.icons.filled.Favorite
import androidx.compose.foundation.clickable
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.MyLocation
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.TextButton
import androidx.compose.material.icons.outlined.History
import androidx.compose.material.icons.outlined.Close
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil3.compose.AsyncImage
import com.onroad.app.data.Api
import com.onroad.app.data.City
import com.onroad.app.data.Hit
import com.onroad.app.data.ModelSummary
import com.onroad.app.data.Prefs
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import javax.inject.Inject

@HiltViewModel
class BrowseVM @Inject constructor(val api: Api, val prefs: Prefs) : ViewModel()

@Composable
private fun Header(title: String, sub: String? = null, onBack: () -> Unit) = Row(
    Modifier.fillMaxWidth().statusBarsPadding().padding(start = 4.dp, end = 16.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically,
) {
    IconButton(onBack) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") }
    Column { Text(title, style = MaterialTheme.typography.titleLarge); sub?.let { Text(it, color = Mute, style = MaterialTheme.typography.bodyMedium) } }
}

/** One brand's line-up, grouped by body type (Hatchback, Sedan, SUV…), most-bought first. */
/** One brand's lineup: Explore scoped to the brand, with the same sort and filter bar. */
@Composable
fun BrandScreen(slug: String, name: String, onModel: (String) -> Unit, onBack: () -> Unit, vm: BrowseVM = hiltViewModel()) =
    ExploreScreen(onModel = onModel, onSearch = {}, brand = slug to name, onBack = onBack, vm = vm)

@Composable
fun ModelCard(m: ModelSummary, img: String?, saved: Boolean? = null, onHeart: () -> Unit = {}, comparing: Boolean? = null, onCompare: () -> Unit = {},
              onClick: () -> Unit) = Tile(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp).pressable(onClick), pad = 14) {
    Column {
        Box {
            VehicleImage(img, m.name, Modifier.fillMaxWidth().aspectRatio(16 / 9f))
            if (saved != null) HeartIcon(saved, Modifier.align(Alignment.TopEnd).size(40.dp).clip(androidx.compose.foundation.shape.CircleShape)
                .background(Panel.copy(alpha = 0.9f)).clickable(onClick = onHeart).padding(if (saved) 2.dp else 9.dp))
            if (comparing != null) Text(if (comparing) "✓ Comparing" else "+ Compare", style = MaterialTheme.typography.labelMedium,
                color = if (comparing) Color.White else Ink,
                modifier = Modifier.align(Alignment.BottomStart).clip(Corner).background(if (comparing) Ignition else Panel.copy(alpha = 0.92f))
                    .clickable(onClick = onCompare).padding(horizontal = 10.dp, vertical = 6.dp))
        }
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(m.name, style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
            m.salesRank?.takeIf { it <= 25 }?.let { Text("No. $it in India", style = MaterialTheme.typography.labelMedium, color = Ignition) }
        }
        Text(range(m.fromInr, m.toInr), style = MaterialTheme.typography.titleMedium, color = Ink)
        Spacer(Modifier.height(6.dp))
        // one quiet line instead of a row of tinted pills
        val meta = listOfNotNull(m.variants.takeIf { it > 0 }?.let { "$it variants" }, m.fuels?.split(",")?.map { it.trim() }?.filter { it.isNotBlank() }?.joinToString(", ")?.takeIf { it.isNotBlank() })
        if (meta.isNotEmpty() || m.offers > 0) Text(buildString { append(meta.joinToString(" · ")) },
            style = MaterialTheme.typography.bodySmall, color = Mute, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
        if (m.offers > 0) Text("${m.offers} offer${if (m.offers > 1) "s" else ""} running", style = MaterialTheme.typography.labelMedium, color = Good)
    }
}

@Composable
fun SearchScreen(onModel: (String) -> Unit, onBack: () -> Unit, vm: BrowseVM = hiltViewModel()) {
    var q by remember { mutableStateOf("") }
    var hits by remember { mutableStateOf<List<Hit>>(emptyList()) }
    var searched by remember { mutableStateOf("") }
    var recent by remember { mutableStateOf(vm.prefs.recentSearches) }
    val city by vm.prefs.city.collectAsStateWithLifecycle()
    LaunchedEffect(q) {
        delay(200)
        val t = q.trim()
        hits = if (t.length >= 2) runCatching { vm.api.search(t) }.getOrDefault(emptyList()) else emptyList()
        searched = t
    }
    LaunchedEffect(q) { if (q.trim().length >= 3) { delay(1500); com.onroad.app.data.Track.search(q.trim()) } }      // once the buyer stops typing
    fun open(id: String, label: String) { vm.prefs.addRecentSearch(id, label); recent = vm.prefs.recentSearches; onModel(id) }
    val typing = q.trim().length >= 2
    LazyColumn(Modifier.fillMaxSize()) {
        item {
            Header("Search", null, onBack)
            OutlinedTextField(q, { q = it }, placeholder = { Text("Creta, Nexon, Thar…") }, singleLine = true, shape = RoundedCornerShape(14.dp),
                trailingIcon = { if (q.isNotEmpty()) IconButton({ q = "" }) { Icon(Icons.Outlined.Close, "Clear") } },
                modifier = Modifier.fillMaxWidth().padding(16.dp))
        }
        if (!typing) {
            if (recent.isNotEmpty()) {
                item {
                    Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text("Recent", style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                        TextButton({ vm.prefs.recentSearches = emptyList(); recent = emptyList() }) { Text("Clear", color = Ignition) }
                    }
                }
                items(recent, key = { "r" + it.first }) { (id, label) ->
                    Row(Modifier.fillMaxWidth().clickable { open(id, label) }.padding(horizontal = 20.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Outlined.History, null, tint = Mute, modifier = Modifier.size(18.dp)); Spacer(Modifier.width(12.dp))
                        Text(label, style = MaterialTheme.typography.bodyLarge)
                    }
                }
            }
            item { TopSearches(city, vm) { id, label -> open(id, label) } }
        }
        items(hits, key = { it.id }) { h ->
            Row(Modifier.fillMaxWidth().clickable { open(h.id, "${h.brand} ${h.name}") }.padding(horizontal = 20.dp, vertical = 14.dp)) {
                Column(Modifier.weight(1f)) {
                    Text("${h.brand} ${h.name}", style = MaterialTheme.typography.titleMedium)
                    h.note?.let { Text(it, color = Ignition, style = MaterialTheme.typography.bodySmall) }
                }
                Text(lakh(h.fromInr), color = Mute)
            }
        }
        if (typing && hits.isEmpty() && searched == q.trim()) item {
            Text("No cars or bikes match \"${q.trim()}\". Try a brand or model name, like Tata or Swift.", color = Mute,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 12.dp))
        }
    }
}

/** City list (prices + road tax follow the city). "Use my location" takes a fresh fix and picks the nearest supported city. */
@Composable
fun CityScreen(onBack: () -> Unit, vm: BrowseVM = hiltViewModel()) {
    var cities by remember { mutableStateOf<List<City>>(emptyList()) }
    var q by remember { mutableStateOf("") }
    var status by remember { mutableStateOf<String?>(null) }
    val city by vm.prefs.city.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { cities = runCatching { vm.api.cities() }.getOrDefault(emptyList()) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var locOff by remember { mutableStateOf(false) }
    val locate = com.onroad.app.data.rememberLocator(vm.prefs) { loc, problem ->
        locOff = problem == com.onroad.app.data.LocationProblem.Off
        if (loc == null) { status = problem?.message ?: com.onroad.app.data.LocationProblem.NoFix.message; return@rememberLocator }
        scope.launch {
            if (cities.isEmpty()) cities = runCatching { vm.api.cities() }.getOrDefault(emptyList())
            val near = cities.minByOrNull { com.onroad.app.data.kmBetween(loc.latitude, loc.longitude, it.lat, it.lng) }
            if (near == null) { status = "Couldn't load the city list. Check your internet connection."; return@launch }
            val km = com.onroad.app.data.kmBetween(loc.latitude, loc.longitude, near.lat, near.lng)
            vm.prefs.setCity(near.name)
            status = "Prices for ${near.name}, ${near.stateName} (${"%.0f".format(km)} km from you). Showrooms are sorted by distance from where you are."
        }
    }
    LazyColumn(Modifier.fillMaxSize()) {
        item {
            Header("Your city", "Prices and road tax follow your city", onBack)
            Row(Modifier.fillMaxWidth().padding(16.dp).clip(RoundedCornerShape(14.dp)).background(Ignition.copy(alpha = 0.12f))
                .clickable { status = "Finding you…"; locate() }.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Outlined.MyLocation, null, tint = Ignition); Spacer(Modifier.padding(6.dp))
                Column {
                    Text("Use my location", color = Ignition, style = MaterialTheme.typography.titleMedium)
                    Text(status ?: "Nearest city for prices, nearest showrooms by distance", color = Mute, style = MaterialTheme.typography.bodySmall)
                }
            }
            if (locOff) Art("location-permission", Modifier.fillMaxWidth().height(150.dp))
            if (locOff) Text("Turn on location", color = Ignition, style = MaterialTheme.typography.labelLarge,
                modifier = Modifier.padding(start = 20.dp, bottom = 8.dp).clickable { com.onroad.app.data.openLocationSettings(ctx) })
            OutlinedTextField(q, { q = it }, placeholder = { Text("Search city or state") }, singleLine = true, shape = RoundedCornerShape(14.dp),
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp))
        }
        items(cities.filter { "${it.name} ${it.stateName}".contains(q, true) }, key = { it.name }) { c ->
            Row(Modifier.fillMaxWidth().clickable { vm.prefs.lat = c.lat; vm.prefs.lng = c.lng; vm.prefs.setCity(c.name); onBack() }.padding(horizontal = 20.dp, vertical = 14.dp)) {
                Column(Modifier.weight(1f)) { Text(c.name, style = MaterialTheme.typography.titleMedium); Text(c.stateName, color = Mute) }
                if (c.name == city) Chip("Selected", Ignition)
            }
        }
    }
}
