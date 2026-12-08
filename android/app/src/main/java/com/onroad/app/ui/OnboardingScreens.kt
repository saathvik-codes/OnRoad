package com.onroad.app.ui

import androidx.compose.foundation.layout.FlowRow
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material3.HorizontalDivider
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.Logout
import androidx.compose.material.icons.outlined.CurrencyRupee
import androidx.compose.material.icons.outlined.Dns
import androidx.compose.material.icons.outlined.LocationOn
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material.icons.automirrored.outlined.ReceiptLong
import androidx.compose.material.icons.outlined.Storefront
import androidx.compose.material.icons.outlined.Visibility
import androidx.compose.material.icons.outlined.VisibilityOff
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.onroad.app.data.LoginIn
import com.onroad.app.data.SignupIn
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import retrofit2.HttpException

private const val STEPS = 5

/** First run, one decision per screen: promise, city, what you want, alerts, account. Plain type, hairlines, no badges. */
@Composable
fun WelcomeScreen(onCity: () -> Unit, onDone: (signIn: Boolean) -> Unit, vm: BrowseVM = hiltViewModel()) {
    var step by remember { mutableStateOf(0) }
    val scope = rememberCoroutineScope()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val city by vm.prefs.city.collectAsStateWithLifecycle()
    var locMsg by remember { mutableStateOf<String?>(null) }
    var cities by remember { mutableStateOf<List<com.onroad.app.data.City>>(emptyList()) }
    var bands by remember { mutableStateOf<List<com.onroad.app.data.Band>>(emptyList()) }
    var budget by remember { mutableStateOf(vm.prefs.prefBudget) }
    var bodies by remember { mutableStateOf(vm.prefs.prefBodies) }
    LaunchedEffect(Unit) {
        cities = runCatching { vm.api.cities() }.getOrElse { emptyList() }
        bands = runCatching { vm.api.bands() }.getOrElse { emptyList() }
    }
    val locate = com.onroad.app.data.rememberLocator(vm.prefs) { loc, problem ->
        scope.launch {
            if (loc == null) { locMsg = (problem ?: com.onroad.app.data.LocationProblem.NoFix).message; return@launch }
            val near = cities.minByOrNull { com.onroad.app.data.kmBetween(loc.latitude, loc.longitude, it.lat, it.lng) }
            locMsg = if (near != null) { vm.prefs.setCity(near.name); "Set to ${near.name}, the nearest city we cover." } else "Location saved. Pick your city from the list."
        }
    }
    val askNotify = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { step = 4 }
    fun finish(signIn: Boolean) { vm.prefs.prefBudget = budget; vm.prefs.prefBodies = bodies; vm.prefs.onboarded = true; onDone(signIn) }

    Column(Modifier.fillMaxSize().background(Night).statusBarsPadding().navigationBarsPadding().padding(horizontal = 24.dp)) {
        // top line: back, "2 of 5", skip; below it a hairline that fills as you go
        Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            if (step > 0) IconButton({ step -= 1 }, Modifier.size(40.dp)) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") } else Spacer(Modifier.size(40.dp))
            Text("${step + 1} of $STEPS", color = Mute, style = MaterialTheme.typography.labelLarge, modifier = Modifier.weight(1f).padding(start = 4.dp))
            TextButton({ finish(false) }) { Text("Skip", color = Mute) }
        }
        Box(Modifier.fillMaxWidth().height(2.dp).background(Line)) { Box(Modifier.fillMaxWidth((step + 1f) / STEPS).height(2.dp).background(Ignition)) }
        AnimatedContent(step, Modifier.weight(1f).fillMaxWidth(), label = "step") { s ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(top = 28.dp, bottom = 12.dp)) {
                when (s) {
                    0 -> {
                        Row(verticalAlignment = Alignment.Bottom) {
                            Text("on", style = MaterialTheme.typography.headlineMedium); Text("road", style = MaterialTheme.typography.headlineMedium, color = Ignition)
                        }
                        Spacer(Modifier.height(18.dp))
                        Text("The price you will actually pay.", style = MaterialTheme.typography.displaySmall)
                        Spacer(Modifier.height(10.dp))
                        Text("Not the brochure number. The on-road figure, line by line, for your city.", color = Mute, style = MaterialTheme.typography.bodyLarge)
                        Spacer(Modifier.height(22.dp))
                        OnboardingArt("price")
                        Spacer(Modifier.height(22.dp))
                        listOf("Ex-showroom price from the maker, for your city",
                            "Road tax, registration and insurance from your state's rules",
                            "Official showrooms by distance, with buyer ratings").forEachIndexed { i, line ->
                            HorizontalDivider(color = Line)
                            Row(Modifier.padding(vertical = 14.dp), verticalAlignment = Alignment.Top) {
                                Text("0${i + 1}", style = MaterialTheme.typography.titleLarge, color = Ignition, modifier = Modifier.width(40.dp))
                                Text(line, style = MaterialTheme.typography.bodyLarge)
                            }
                        }
                        HorizontalDivider(color = Line)
                    }
                    1 -> {
                        Text("Where will you buy?", style = MaterialTheme.typography.displaySmall)
                        Spacer(Modifier.height(8.dp))
                        Text("Taxes and prices change by state, so we start with your city.", color = Mute, style = MaterialTheme.typography.bodyLarge)
                        Spacer(Modifier.height(16.dp))
                        Text(if (locMsg == null) "Use my location" else locMsg!!, color = Ignition, style = MaterialTheme.typography.labelLarge,
                            modifier = Modifier.clickable { locMsg = "Finding you…"; locate() }.padding(vertical = 6.dp))
                        Spacer(Modifier.height(6.dp))
                        val top = (listOf(city) + cities.map { it.name }.filter { it != city }).take(8)
                        top.forEach { c ->
                            HorizontalDivider(color = Line)
                            Row(Modifier.fillMaxWidth().clickable { vm.prefs.setCity(c) }.padding(vertical = 15.dp), verticalAlignment = Alignment.CenterVertically) {
                                Text(c, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, color = if (c == city) Ink else Mute)
                                if (c == city) Icon(Icons.Outlined.Check, "Selected", tint = Ignition, modifier = Modifier.size(20.dp))
                            }
                        }
                        HorizontalDivider(color = Line)
                        Text("Other city ›", color = Mute, modifier = Modifier.clickable(onClick = onCity).padding(vertical = 14.dp))
                    }
                    2 -> {
                        Text("What are you looking for?", style = MaterialTheme.typography.displaySmall)
                        Spacer(Modifier.height(8.dp))
                        Text("Optional. It only decides what we show first.", color = Mute, style = MaterialTheme.typography.bodyLarge)
                        Spacer(Modifier.height(20.dp))
                        Text("BUDGET", style = MaterialTheme.typography.labelSmall, color = Mute)
                        bands.forEach { b ->
                            HorizontalDivider(color = Line)
                            Row(Modifier.fillMaxWidth().clickable { budget = if (budget == b.id) null else b.id }.padding(vertical = 13.dp),
                                verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(b.label, style = MaterialTheme.typography.titleMedium)
                                    if (b.hint.isNotBlank()) Text(b.hint, color = Mute, style = MaterialTheme.typography.bodySmall)
                                }
                                if (budget == b.id) Icon(Icons.Outlined.Check, "Selected", tint = Ignition, modifier = Modifier.size(20.dp))
                            }
                        }
                        HorizontalDivider(color = Line)
                        Spacer(Modifier.height(22.dp))
                        Text("BODY TYPE", style = MaterialTheme.typography.labelSmall, color = Mute)
                        Spacer(Modifier.height(8.dp))
                        androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            CAR_BODIES.forEach { b ->
                                val on = b in bodies
                                Text(b, style = MaterialTheme.typography.labelLarge, color = if (on) Color.White else Ink,
                                    modifier = Modifier.clip(Corner).background(if (on) Ink else Color.Transparent).border(1.dp, if (on) Ink else Line, Corner)
                                        .clickable { bodies = if (on) bodies - b else bodies + b }.padding(horizontal = 14.dp, vertical = 9.dp))
                            }
                        }
                    }
                    3 -> {
                        Text("Hear when a price drops.", style = MaterialTheme.typography.displaySmall)
                        Spacer(Modifier.height(8.dp))
                        Text("Save a car and we message you when its price falls, or a new offer lands in $city. Nothing else.", color = Mute,
                            style = MaterialTheme.typography.bodyLarge)
                        Spacer(Modifier.height(20.dp))
                        Art("notifications-permission", Modifier.fillMaxWidth().height(220.dp))
                    }
                    else -> {
                        Text("Keep your garage.", style = MaterialTheme.typography.displaySmall)
                        Spacer(Modifier.height(8.dp))
                        Text("An account saves your cars, price alerts and quotes across phones. You can browse everything without one.", color = Mute,
                            style = MaterialTheme.typography.bodyLarge)
                        Spacer(Modifier.height(20.dp))
                        Art("signin", Modifier.fillMaxWidth().height(200.dp))
                    }
                }
            }
        }
        Column(Modifier.padding(bottom = 16.dp, top = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            fun next() { step += 1 }
            when (step) {
                3 -> {
                    Button({
                        vm.prefs.askedNotify = true
                        if (android.os.Build.VERSION.SDK_INT >= 33) askNotify.launch(android.Manifest.permission.POST_NOTIFICATIONS) else step = 4
                    }, Modifier.fillMaxWidth().height(54.dp), colors = ButtonDefaults.buttonColors(containerColor = Ignition), shape = Corner) {
                        Text("Turn on alerts", fontWeight = FontWeight.SemiBold) }
                    TextButton({ vm.prefs.askedNotify = true; next() }, Modifier.fillMaxWidth()) { Text("Not now", color = Mute) }
                }
                4 -> {
                    Button({ finish(true) }, Modifier.fillMaxWidth().height(54.dp), colors = ButtonDefaults.buttonColors(containerColor = Ignition), shape = Corner) {
                        Text("Create account or sign in", fontWeight = FontWeight.SemiBold) }
                    TextButton({ finish(false) }, Modifier.fillMaxWidth()) { Text("Browse without an account", color = Ink) }
                }
                else -> Button({ next() }, Modifier.fillMaxWidth().height(54.dp), colors = ButtonDefaults.buttonColors(containerColor = Ignition), shape = Corner) {
                    Text(if (step == 0) "Get started" else "Continue", fontWeight = FontWeight.SemiBold) }
            }
        }
    }
}

/** Sign in / create account against the same OnRoad accounts as the website. */
@Composable
fun AuthScreen(onBack: () -> Unit, onDone: () -> Unit, vm: BrowseVM = hiltViewModel()) {
    var signup by remember { mutableStateOf(false) }
    var name by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }
    var pw by remember { mutableStateOf("") }
    var show by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    fun submit() {
        error = when {
            signup && name.isBlank() -> "Enter your name"
            !email.contains('@') -> "Enter a valid email"
            pw.length < 8 -> "Password needs at least 8 characters"
            else -> null
        }
        if (error != null) return
        busy = true
        scope.launch {
            runCatching {
                if (signup) vm.api.signup(SignupIn(name.trim(), email.trim(), phone.trim().ifBlank { null }, pw))
                else vm.api.login(LoginIn(email.trim(), pw))
            }.onSuccess { if (signup) com.onroad.app.data.Track.signUp("email") else com.onroad.app.data.Track.login("email"); vm.prefs.setAccount(it); onDone() }
                .onFailure { e ->
                    error = when ((e as? HttpException)?.code()) {
                        401 -> "Email or password is wrong"
                        409 -> "An account with this email already exists. Sign in instead."
                        429 -> "Too many attempts. Try again in a few minutes."
                        null -> "Can't reach OnRoad. Check your connection."
                        else -> "Something went wrong. Please try again."
                    }
                }
            busy = false
        }
    }

    val ctx = androidx.compose.ui.platform.LocalContext.current
    // Sign in with Google (Credential Manager): Google returns an ID token for our web client, the server verifies it
    fun google() {
        busy = true; error = null
        scope.launch {
            runCatching {
                val clientId = vm.api.googleConfig().clientId ?: error("Google sign-in isn't set up on the server")
                val option = com.google.android.libraries.identity.googleid.GetSignInWithGoogleOption.Builder(clientId).build()
                val req = androidx.credentials.GetCredentialRequest.Builder().addCredentialOption(option).build()
                val cred = androidx.credentials.CredentialManager.create(ctx).getCredential(ctx, req).credential
                val token = com.google.android.libraries.identity.googleid.GoogleIdTokenCredential.createFrom(cred.data).idToken
                vm.api.google(com.onroad.app.data.GoogleIn(token))
            }.onSuccess { com.onroad.app.data.Track.login("google"); vm.prefs.setAccount(it); onDone() }
                .onFailure { e ->
                    error = when (e) {
                        is androidx.credentials.exceptions.GetCredentialCancellationException -> null
                        is androidx.credentials.exceptions.NoCredentialException -> "Add a Google account to this phone to sign in with Google."
                        is androidx.credentials.exceptions.GetCredentialException -> "Google sign-in isn't available right now. Use email instead."
                        is HttpException -> if (e.code() == 401) "Google sign-in couldn't be verified. Try again." else "Something went wrong. Please try again."
                        else -> e.message ?: "Can't reach OnRoad. Check your connection."
                    }
                }
            busy = false
        }
    }

    Column(Modifier.fillMaxSize().background(Night).verticalScroll(rememberScrollState()).statusBarsPadding().navigationBarsPadding().imePadding()) {
        IconButton(onBack, Modifier.padding(4.dp)) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") }
        Column(Modifier.padding(horizontal = 24.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Art("signin", Modifier.fillMaxWidth().height(170.dp))
            Text(if (signup) "Create your account" else "Welcome back", style = MaterialTheme.typography.displaySmall)
            Text(if (signup) "Save cars, get dealer quotes and rate the showroom you bought from." else "Sign in to see your saved cars and quotes.", color = Mute)
            Row(Modifier.fillMaxWidth().clip(Corner).background(Panel2).padding(4.dp)) {
                listOf(false to "Sign in", true to "Create account").forEach { (k, l) ->
                    Text(l, textAlign = TextAlign.Center, fontWeight = FontWeight.SemiBold, color = if (signup == k) Color.White else Mute,
                        modifier = Modifier.weight(1f).clip(Corner).background(if (signup == k) Ignition else Color.Transparent)
                            .clickable { signup = k; error = null }.padding(vertical = 10.dp))
                }
            }
            // Google's own "Sign in with Google" button: official G mark, Roboto Medium, the light/dark colours
            // from the branding guidelines (developers.google.com/identity/branding-guidelines)
            androidx.compose.material3.OutlinedButton(::google, Modifier.fillMaxWidth().height(52.dp), enabled = !busy,
                border = androidx.compose.foundation.BorderStroke(1.dp, if (IsDark) Color(0xFF8E918F) else Color(0xFF747775)),
                colors = ButtonDefaults.outlinedButtonColors(containerColor = if (IsDark) Color(0xFF131314) else Color.White),
                shape = Corner) {
                androidx.compose.foundation.Image(androidx.compose.ui.res.painterResource(com.onroad.app.R.drawable.ic_google_g), null,
                    Modifier.size(20.dp))
                androidx.compose.foundation.layout.Spacer(Modifier.width(12.dp))
                Text("Continue with Google", color = if (IsDark) Color(0xFFE3E3E3) else Color(0xFF1F1F1F),
                    fontFamily = androidx.compose.ui.text.font.FontFamily.SansSerif, fontWeight = FontWeight.Medium, fontSize = androidx.compose.ui.unit.TextUnit(15f, androidx.compose.ui.unit.TextUnitType.Sp))
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f).height(1.dp).background(Line)); Text("  or with email  ", color = Mute, style = MaterialTheme.typography.bodySmall)
                Box(Modifier.weight(1f).height(1.dp).background(Line))
            }
            if (signup) OutlinedTextField(name, { name = it.take(80) }, Modifier.fillMaxWidth(), label = { Text("Full name") }, singleLine = true)
            OutlinedTextField(email, { email = it.take(120) }, Modifier.fillMaxWidth(), label = { Text("Email") }, singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email))
            if (signup) OutlinedTextField(phone, { phone = it.filter { c -> c.isDigit() || c == '+' }.take(14) }, Modifier.fillMaxWidth(),
                label = { Text("Mobile (optional)") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone))
            OutlinedTextField(pw, { pw = it.take(200) }, Modifier.fillMaxWidth(), label = { Text("Password") }, singleLine = true,
                visualTransformation = if (show) VisualTransformation.None else PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                trailingIcon = { IconButton({ show = !show }) { Icon(if (show) Icons.Outlined.VisibilityOff else Icons.Outlined.Visibility, if (show) "Hide" else "Show") } })
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            Button(::submit, Modifier.fillMaxWidth().height(54.dp), enabled = !busy, colors = ButtonDefaults.buttonColors(containerColor = Ignition), shape = Corner) {
                Text(if (busy) "Please wait…" else if (signup) "Create account" else "Sign in", fontWeight = FontWeight.SemiBold)
            }
            TextButton(onClick = onDone, Modifier.align(Alignment.CenterHorizontally)) { Text("Not now", color = Mute) }
        }
    }
}

/** Account: who is signed in, sign out, and the server address (for testing against a local API). */
@Composable
fun AccountScreen(onBack: () -> Unit, onSignIn: () -> Unit, vm: BrowseVM = hiltViewModel()) {
    val acc by vm.prefs.account.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    var server by remember { mutableStateOf(vm.prefs.server()) }
    LaunchedEffect(Unit) { if (vm.prefs.session != null) runCatching { vm.api.me() }.onSuccess { vm.prefs.setAccount(it) }.onFailure { e ->
            // only a 401 means signed out; a sleeping or unreachable server keeps the saved account
            if ((e as? retrofit2.HttpException)?.code() == 401) { vm.prefs.session = null; vm.prefs.setAccount(null) } } }
    Column(Modifier.fillMaxSize().background(Night).verticalScroll(rememberScrollState()).statusBarsPadding().navigationBarsPadding().imePadding()) {
        Row(Modifier.padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onBack) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") }
            Text("My garage", style = MaterialTheme.typography.titleLarge)
        }
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Tile(Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(52.dp).clip(CircleShape).background(Ignition), contentAlignment = Alignment.Center) {
                        val a = acc
                        if (a != null && a.name.isNotBlank()) Text(a.name.take(1).uppercase(), style = MaterialTheme.typography.titleLarge, color = Color.White)
                        else Icon(Icons.Outlined.Person, null, tint = Color.White)
                    }
                    Spacer(Modifier.width(14.dp))
                    Column(Modifier.weight(1f)) {
                        Text(acc?.name ?: "Not signed in", style = MaterialTheme.typography.titleMedium)
                        Text(acc?.email ?: "Sign in to save cars and get dealer quotes", color = Mute, style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
            if (acc == null) Button(onSignIn, Modifier.fillMaxWidth().height(52.dp), colors = ButtonDefaults.buttonColors(containerColor = Ignition), shape = Corner) { Text("Sign in or create account") }
            else OutlinedButton(onClick = { scope.launch { runCatching { vm.api.logout() }; vm.prefs.session = null; vm.prefs.setAccount(null) } },
                Modifier.fillMaxWidth().height(52.dp), shape = Corner) { Icon(Icons.AutoMirrored.Outlined.Logout, null); Spacer(Modifier.width(8.dp)); Text("Sign out", color = Ink) }
            Tile(Modifier.fillMaxWidth()) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) { Icon(Icons.Outlined.Dns, null, tint = Mute); Spacer(Modifier.width(8.dp)); Text("Server", fontWeight = FontWeight.SemiBold) }
                    OutlinedTextField(server, { server = it }, Modifier.fillMaxWidth(), singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
                    TextButton(onClick = { vm.prefs.setServer(if (server.startsWith("http")) server else "http://$server") }) { Text("Save", color = Ignition) }
                }
            }
            Text("Prices are the manufacturers' own; taxes follow each state's official rules.", color = Mute, style = MaterialTheme.typography.bodyMedium)
        }
    }
}


/** A character illustration for an onboarding slide (unDraw, recoloured to the OnRoad orange; assets/onboarding),
 *  on a white card so its dark details stay visible in dark mode too. */
@Composable
private fun OnboardingArt(name: String) = Box(Modifier.fillMaxWidth().aspectRatio(1.5f), contentAlignment = Alignment.Center) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val generated = if (hasArt(ctx, name)) name else "onb-$name"
    if (hasArt(ctx, generated)) coil3.compose.AsyncImage("file:///android_asset/illustrations/$generated.webp", null,
        contentScale = androidx.compose.ui.layout.ContentScale.Fit, modifier = Modifier.fillMaxSize())
}
