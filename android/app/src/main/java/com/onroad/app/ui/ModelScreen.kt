package com.onroad.app.ui

import androidx.compose.foundation.layout.fillMaxHeight
import android.content.Intent
import android.net.Uri
import androidx.compose.material3.HorizontalDivider
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Call
import androidx.compose.material.icons.outlined.BookmarkAdd
import androidx.compose.material.icons.outlined.Directions
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.Shield
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material.icons.filled.Favorite
import androidx.compose.material.icons.outlined.FavoriteBorder
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import kotlinx.coroutines.launch
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil3.compose.AsyncImage
import com.onroad.app.data.ModelDetail
import com.onroad.app.data.VariantSpecs

private enum class Tab(val label: String) { Price("On-road price"), Specs("Specs & features"), Ownership("Insurance & RTA"), Emi("EMI & loans"), Videos("Videos"),
    Safety("Safety"), Showrooms("Showrooms"), Offers("Offers") }

@Composable
fun ModelScreen(id: String, onBack: () -> Unit, onSignIn: () -> Unit = {}, onModel: (String) -> Unit = {}, vm: BrowseVM = hiltViewModel()) {
    val city by vm.prefs.city.collectAsStateWithLifecycle()
    var rateDealer by remember { mutableStateOf<com.onroad.app.data.Dealer?>(null) }
    var m by remember { mutableStateOf<ModelDetail?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var sel by remember { mutableStateOf<String?>(null) }
    var tab by remember { mutableStateOf(Tab.Price) }
    var alertDone by remember { mutableStateOf<String?>(null) }
    var specs by remember { mutableStateOf<VariantSpecs?>(null) }
    var rates by remember { mutableStateOf<List<com.onroad.app.data.LoanRate>>(emptyList()) }
    val acc by vm.prefs.account.collectAsStateWithLifecycle()
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    var askQuote by remember { mutableStateOf(false) }
    var trackAsk by remember { mutableStateOf(false) }
    var picking by remember { mutableStateOf(false) }
    var ownership by remember { mutableStateOf<com.onroad.app.data.Ownership?>(null) }
    var ownFailed by remember { mutableStateOf(false) }
    LaunchedEffect(m?.id) { m?.let { md -> rates = runCatching { vm.api.loanRates(md.brandVehicleType ?: md.vehicleType ?: "car") }.getOrElse { emptyList() } } }
    val ctx = LocalContext.current
    val activity = androidx.compose.ui.platform.LocalContext.current as? android.app.Activity
    LaunchedEffect(id) { activity?.let { Ads.onCarOpened(it) } }
    LaunchedEffect(id, city) {
        val (b, s) = id.split("/", limit = 2)
        runCatching { vm.api.model(b, s, city, vm.prefs.lat, vm.prefs.lng) }.onSuccess { m = it } .onFailure { e -> android.util.Log.e("model", "load failed", e); err = "Couldn't load this car." }
    }
    var retry by remember { mutableStateOf(0) }
    val loadedAt = remember { longArrayOf(System.currentTimeMillis()) }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) {
        if (System.currentTimeMillis() - loadedAt[0] > 120_000) { loadedAt[0] = System.currentTimeMillis(); retry++ }
    }
    LaunchedEffect(retry) { if (retry > 0) { err = null; val (b2, s2) = id.split("/", limit = 2)
        runCatching { vm.api.model(b2, s2, city, vm.prefs.lat, vm.prefs.lng) }.onSuccess { m = it }.onFailure { err = "Couldn't load this car. Check your connection." } } }
    m?.let { d -> androidx.compose.runtime.LaunchedEffect(d.id) { vm.prefs.addViewed(d.id, d.name, d.brandName, d.imageUrl) } }
    val model = m ?: return Column(Modifier.fillMaxSize()) {
        ScreenHeader("", null, onBack)
        Column(Modifier.fillMaxWidth().padding(top = 100.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            if (err == null) CircularProgressIndicator(color = Ignition)
            else { Text(err!!, color = Mute); androidx.compose.material3.TextButton({ retry++ }) { Text("Try again", color = Ignition) } }
        }
    }
    val variant = model.variants.firstOrNull { it.id == sel } ?: model.variants.firstOrNull { it.exShowroomInr != null } ?: model.variants.firstOrNull()
    LaunchedEffect(variant?.id) { specs = null; specs = variant?.let { v -> runCatching { vm.api.specs(v.id) }.getOrNull() } }
    LaunchedEffect(variant?.id, city, tab) {
        if (tab == Tab.Ownership && variant != null) { ownership = null; ownFailed = false
            runCatching { vm.api.ownership(variant.id, city) }.onSuccess { ownership = it }.onFailure { ownFailed = true } }
    }
    LaunchedEffect(model.id) { com.onroad.app.data.Track.viewCar(model.id, model.brandSlug, city, model.variants.mapNotNull { it.exShowroomInr }.minOrNull()) }
    LaunchedEffect(sel) { sel?.let { s -> com.onroad.app.data.Track.pickVariant(s, variant?.onroad?.let { it.totalInr - it.refundableInr }) } }
    // the costliest variant's equipment = everything the model offers; used to show what this variant lacks
    var topSpecs by remember { mutableStateOf<VariantSpecs?>(null) }
    val topId = model.variants.filter { it.exShowroomInr != null }.maxByOrNull { it.exShowroomInr!! }?.id
    LaunchedEffect(topId) { topSpecs = topId?.let { runCatching { vm.api.specs(it) }.getOrNull() } }
    val prices = model.variants.mapNotNull { it.exShowroomInr }

    Box(Modifier.fillMaxSize()) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 110.dp)) {
        item {
            Row(Modifier.fillMaxWidth().statusBarsPadding().padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onBack) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") }
                Text(model.brandName, color = Mute, modifier = Modifier.weight(1f))
                val wished by vm.prefs.wishlist.collectAsStateWithLifecycle()
                IconButton({ vm.prefs.toggleWish(model.id) }) { HeartIcon(model.id in wished, Modifier.size(28.dp)) }
                IconButton({
                    if (variant == null) return@IconButton
                    if (acc == null) onSignIn() else trackAsk = true
                }) { Icon(Icons.Outlined.BookmarkAdd, "Save and track price", tint = Ink) }
            }
            Gallery(model.gallery.ifEmpty { listOfNotNull(model.imageUrl?.let { com.onroad.app.data.GalleryItem(it, model.name) }) },
                variant?.imageUrl, variant?.name) { u -> vm.prefs.img(u, 1200) }
            Column(Modifier.padding(horizontal = 20.dp)) {
                Text(model.name, style = MaterialTheme.typography.displaySmall)
                Text(range(prices.minOrNull(), prices.maxOrNull()), style = MaterialTheme.typography.titleLarge, color = Ignition)
                val pc = variant?.priceCity
                Text(when {
                    pc == null || pc.equals(city, true) -> "Ex-showroom price in $city"
                    pc == "India (national)" -> "Ex-showroom · same price across India"
                    else -> "Ex-showroom · $city (${model.brandName} lists the nearest price, $pc)"
                } + " · ${model.variants.size} variants", color = Mute)
            }
            // key specs at a glance (engine, power, mileage / range, seats), from this variant's official sheet
            Spacer(Modifier.height(14.dp))
            VariantCard(variant, model.variants.size) { picking = true }
            val glance = HEADLINE_SPECS.mapNotNull { (label, rx) -> findSpec(specs?.specs, rx)?.let { label to it } }.take(6)
            if (glance.isNotEmpty()) Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 12.dp)) { KeySpecGrid(glance) }
        }
        @OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
        stickyHeader {
            // underlined tabs that stay under the status bar while the page scrolls
            Row(Modifier.fillMaxWidth().background(Night).statusBarsPadding().horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp)) {
                Tab.entries.filter { it != Tab.Offers || model.offers.isNotEmpty() }.forEach { t ->
                    val on = t == tab
                    Column(Modifier.clickable { tab = t }.padding(horizontal = 12.dp).padding(top = 12.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(t.label, style = MaterialTheme.typography.labelLarge, color = if (on) Ink else Mute,
                            fontWeight = if (on) FontWeight.Bold else FontWeight.Normal)
                        Spacer(Modifier.height(8.dp))
                        Box(Modifier.height(3.dp).fillMaxWidth().clip(RoundedCornerShape(topStart = 3.dp, topEnd = 3.dp)).background(if (on) Ignition else androidx.compose.ui.graphics.Color.Transparent))
                    }
                }
            }
            HorizontalDivider(color = Line)
        }
        when (tab) {
            Tab.Price -> item {
                val b = variant?.onroad
                Tile(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
                    if (b == null) Text("This variant has no published price.", color = Mute) else Column {
                        Text("ON-ROAD IN ${b.stateName.uppercase()}", style = MaterialTheme.typography.labelSmall, color = Mute)
                        Text(rupees(b.totalInr - b.refundableInr), style = MaterialTheme.typography.displaySmall)
                        if (b.refundableInr > 0) Text("+ ${rupees(b.refundableInr)} TCS, which you get back in your tax return", color = Mute)
                        Spacer(Modifier.height(10.dp))
                        // where the money goes: one bar, each segment sized by its share of the total (largest line first)
                        val parts = b.lines.filter { !it.refundable && (it.amountInr ?: 0) > 0 }
                        val sum = parts.sumOf { it.amountInr ?: 0 }.coerceAtLeast(1)
                        if (parts.size > 1) {
                            Row(Modifier.fillMaxWidth().height(10.dp).clip(RoundedCornerShape(5.dp))) {
                                parts.sortedByDescending { it.amountInr }.forEachIndexed { i, l ->
                                    Box(Modifier.weight((l.amountInr ?: 1).toFloat()).fillMaxHeight()
                                        .background(Ignition.copy(alpha = (1f - i * 0.17f).coerceAtLeast(0.2f))))
                                }
                            }
                            Spacer(Modifier.height(4.dp))
                            val top = parts.maxByOrNull { it.amountInr ?: 0 }!!
                            Text("${top.label} is ${(100 * (top.amountInr ?: 0) / sum)}% of the total; the rest is tax, insurance and fees.",
                                style = MaterialTheme.typography.bodySmall, color = Mute)
                            Spacer(Modifier.height(6.dp))
                        }
                        // set like a printed receipt: dotted rules between lines, amounts in tabular figures on the right
                        b.lines.filter { !it.refundable }.forEach { l ->
                            Row(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                                Column(Modifier.weight(1f)) { Text(l.label, style = MaterialTheme.typography.titleMedium); Text(l.basis, color = Mute, style = MaterialTheme.typography.bodyMedium) }
                                Text(if (l.amountInr != null) rupees(l.amountInr) else "—", style = MaterialTheme.typography.titleLarge.copy(fontSize = 16.sp))
                            }
                            DottedRule()
                        }
                        Row(Modifier.fillMaxWidth().padding(top = 12.dp)) {
                            Text("You pay", style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                            Text(rupees(b.totalInr - b.refundableInr), style = MaterialTheme.typography.titleLarge, color = Ignition)
                        }
                    }
                }
                variant?.let { v -> VerdictCard(model.priceHistory, v.id, v.priceCity ?: city, model.offers.size) { if (acc == null) onSignIn() else trackAsk = true } }
                variant?.let { v -> PriceTrend(model.priceHistory, v.id, v.priceCity ?: city) }
                variant?.let { v -> ResaleCard(v.id, city, model.name) }
                WaitingCard(model.id, model.name, city, onSignIn, vm)
            }
            Tab.Emi -> item {
                val total = variant?.onroad?.let { it.totalInr - it.refundableInr }
                Column(Modifier.padding(horizontal = 16.dp)) {
                    if (total == null || total <= 0) Text("This variant has no published price.", color = Mute)
                    else EmiCard(total, variant.fuel == "Electric", rates) { u -> ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(u))) }
                }
            }
            Tab.Ownership -> item { OwnershipTab(ownership, model.brandName, ownFailed) }
            Tab.Specs -> item {
                SpecsSection(model.brandName, variant?.name ?: "", specs, topSpecs) { u -> vm.prefs.img(u, 640) }
            }
            Tab.Videos -> item { VideosTab(model.videos, model.name) }
            Tab.Safety -> if (model.crashTests.isEmpty()) item {
                Text("No official Bharat NCAP or Global NCAP result on record for the ${model.name}.", color = Mute, modifier = Modifier.padding(20.dp))
            } else items(model.crashTests, key = { it.sourceUrl + it.protocol }) { t ->
                Tile(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp).clickable { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(t.videoUrl ?: t.sourceUrl))) }) {
                    Column {
                        Row(verticalAlignment = Alignment.CenterVertically) { Icon(Icons.Outlined.Shield, null, tint = Good); Spacer(Modifier.width(6.dp)); Text(t.agency, color = Good, fontWeight = FontWeight.Bold) }
                        Text(listOfNotNull(t.protocol, t.ratingPublished).joinToString(" · "), color = Mute)
                        Spacer(Modifier.height(8.dp))
                        Text("Adult ${t.adultStars ?: "—"}★   Child ${t.childStars ?: "—"}★", style = MaterialTheme.typography.titleLarge)
                        Text(if (t.videoUrl != null) "Tap to watch the official crash test" else "Tap for the official result", color = Electric)
                    }
                }
            }
            Tab.Showrooms -> if (model.dealers.isEmpty()) item { Text("No showroom listed for $city.", color = Mute, modifier = Modifier.padding(20.dp)) }
            else items(model.dealers, key = { it.id }) { d ->
                Tile(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(d.name, style = MaterialTheme.typography.titleMedium); Text(d.address, color = Mute, maxLines = 2)
                            d.distanceKm?.let { Text("%.1f km away".format(it), color = Electric, style = MaterialTheme.typography.labelLarge) }
                            Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                                d.googleRating?.let { g -> Text("★ %.1f".format(g), color = Amber, fontWeight = FontWeight.Bold)
                                    Text(" Google${d.googleCount?.let { " (%,d)".format(it) } ?: ""}   ", color = Mute, style = MaterialTheme.typography.bodySmall) }
                                d.onroadRating?.takeIf { d.onroadCount > 0 }?.let { r -> Text("★ %.1f".format(r), color = Good, fontWeight = FontWeight.Bold)
                                    Text(" ${d.onroadCount} OnRoad buyer${if (d.onroadCount > 1) "s" else ""}   ", color = Mute, style = MaterialTheme.typography.bodySmall) }
                                Text("Rate", color = Ignition, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold,
                                    modifier = Modifier.clickable { rateDealer = d })
                            }
                        }
                        showroomDirections(d.name, d.address, d.city, d.lat, d.lng)?.let { u -> IconButton({ ctx.startActivity(Intent(Intent.ACTION_VIEW, u)) }) {
                            Icon(Icons.Outlined.Directions, "Directions", tint = Electric) } }
                        d.phone?.let { ph -> IconButton({ ctx.startActivity(Intent(Intent.ACTION_DIAL, Uri.parse("tel:" + ph.split(',', '/')[0].trim()))) }) {
                            Icon(Icons.Outlined.Call, "Call", tint = Ignition) } }
                    }
                }
            }
            Tab.Offers -> items(model.offers, key = { it.title + it.amountInr }) { o ->
                Tile(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)) {
                    Column {
                        Text(o.title, style = MaterialTheme.typography.titleMedium)
                        o.amountInr?.let { Text(rupees(it), color = Good, style = MaterialTheme.typography.titleLarge) }
                        o.validUntil?.let { Text("Valid until $it", color = Mute) }
                        (o.conditions ?: o.details).takeIf { it.isNotBlank() }?.let { Text(it, color = Mute, style = MaterialTheme.typography.bodyMedium) }
                    }
                }
            }
        }
        item { SimilarRow(model, city, vm, onOpen = onModel) }
        item { AdBanner() }
    }
    // pinned: this variant's on-road price and the main action, always in reach
    val onRoad = variant?.onroad?.let { it.totalInr - it.refundableInr }
    Row(Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Panel).border(1.dp, Line)
        .navigationBarsPadding().padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(if (onRoad != null) "On-road · ${variant?.name ?: ""}" else "Price", style = MaterialTheme.typography.labelMedium, color = Mute,
                maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
            Text(onRoad?.let { lakh(it) } ?: lakh(variant?.exShowroomInr), style = MaterialTheme.typography.titleLarge)
        }
        // share this on-road quote (WhatsApp or anywhere): variant, city, total and how it adds up, with a link back
        val shareCtx = androidx.compose.ui.platform.LocalContext.current
        androidx.compose.material3.OutlinedIconButton(onClick = {
            val v = variant ?: return@OutlinedIconButton
            val lines = v.onroad?.lines.orEmpty().filter { (it.amountInr ?: 0) > 0 }.take(5)
                .joinToString("\n") { "• ${it.label}: ${rupees(it.amountInr)}" }
            val text = buildString {
                append("${model.brandName} ${model.name} · ${v.name}")
                listOfNotNull(v.fuel, v.transmission).takeIf { it.isNotEmpty() }?.let { append(" (${it.joinToString(", ")})") }
                append("\nOn-road in $city: ${lakh(onRoad ?: v.exShowroomInr)}")
                if (lines.isNotEmpty()) append("\n$lines")
                append("\n\nChecked on OnRoad: https://onroad-frontend.onrender.com/cars/${model.id}")
            }
            shareCtx.startActivity(android.content.Intent.createChooser(android.content.Intent(android.content.Intent.ACTION_SEND)
                .setType("text/plain").putExtra(android.content.Intent.EXTRA_TEXT, text), "Share this price"))
        }, modifier = Modifier.padding(end = 8.dp).size(50.dp), shape = Corner,
            border = androidx.compose.foundation.BorderStroke(1.dp, Line)) {
            androidx.compose.material3.Icon(androidx.compose.material.icons.Icons.Outlined.Share, "Share this price", tint = Ink)
        }
        androidx.compose.material3.Button(onClick = { if (acc == null) onSignIn() else askQuote = true }, Modifier.height(50.dp),
            colors = androidx.compose.material3.ButtonDefaults.buttonColors(containerColor = Ignition), shape = Corner) {
            Text("Get best price", fontWeight = FontWeight.SemiBold)
        }
    }
    }
    // save + price alert: any drop, or only once it's under a target the buyer picks
    alertDone?.let { msg ->
        androidx.compose.runtime.LaunchedEffect(msg) { kotlinx.coroutines.delay(2600); alertDone = null }
        androidx.compose.material3.AlertDialog(onDismissRequest = { alertDone = null }, confirmButton = {},
            title = { Text("Price alert set") },
            text = { Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.fillMaxWidth()) {
                OnceLottie(com.onroad.app.R.raw.lottie_bell, Modifier.size(110.dp)); Text(msg, color = Mute) } })
    }
    if (trackAsk) variant?.let { v ->
        val now = v.exShowroomInr
        var pick by remember { mutableStateOf<Long?>(null) }
        val options = listOfNotNull(null to "Any price drop") + (if (now != null) listOf(2, 5, 10).map { pct ->
            val t = now * (100 - pct) / 100
            t to "Under ${lakh(t)} (${pct}% less)"
        } else emptyList())
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { trackAsk = false },
            title = { Text("Track ${v.name}") },
            text = {
                Column {
                    Text(if (now != null) "Ex-showroom in $city today: ${lakh(now)}. Alert me:" else "Alert me:", color = Mute,
                        style = MaterialTheme.typography.bodyMedium)
                    Spacer(Modifier.height(8.dp))
                    options.forEach { (t, label) ->
                        Row(Modifier.fillMaxWidth().clip(Corner).clickable { pick = t }.padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                            androidx.compose.material3.RadioButton(pick == t, { pick = t })
                            Text(label, style = MaterialTheme.typography.bodyLarge)
                        }
                    }
                }
            },
            confirmButton = {
                androidx.compose.material3.TextButton({
                    trackAsk = false
                    scope.launch {
                        com.onroad.app.data.Track.saveCar(v.id)
                        runCatching { vm.api.save(com.onroad.app.data.SaveIn(v.id, city, pick)) }.onSuccess {
                            alertDone = if (pick == null) "We'll alert you when the price drops." else "We'll alert you when it's under ${lakh(pick)}."
                        }
                    }
                }) { Text("Save and track", color = Ignition) }
            },
            dismissButton = { androidx.compose.material3.TextButton({ trackAsk = false }) { Text("Cancel", color = Mute) } },
        )
    }
    rateDealer?.let { d ->
        RateSheet(com.onroad.app.data.NearDealer(d.id, model.brandSlug, model.brandName, d.name, d.address, d.city, d.phone, d.lat, d.lng), vm) { posted ->
            rateDealer = null; if (posted) retry++
        }
    }
    if (askQuote) variant?.let { v -> QuoteSheet(v.id, v.name, city, onClose = { askQuote = false }, vm = vm) }
    if (picking) VariantPicker(model.variants, variant?.id, onPick = { sel = it }, onClose = { picking = false })
}


/** Dotted rule between receipt lines. */
@Composable
private fun DottedRule() = androidx.compose.foundation.Canvas(Modifier.fillMaxWidth().height(1.dp)) {
    drawLine(Line, androidx.compose.ui.geometry.Offset(0f, 0f), androidx.compose.ui.geometry.Offset(size.width, 0f), strokeWidth = 2f,
        pathEffect = androidx.compose.ui.graphics.PathEffect.dashPathEffect(floatArrayOf(4f, 6f)))
}
