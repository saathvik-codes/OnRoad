package com.onroad.app.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.material.icons.outlined.FavoriteBorder
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.draw.scale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback

/** Light sweep across a placeholder block while real content loads (replaces static grey boxes). */
fun Modifier.shimmer(): Modifier = composed {
    val x by rememberInfiniteTransition(label = "shimmer").animateFloat(-400f, 1400f,
        infiniteRepeatable(tween(1200, easing = LinearEasing), RepeatMode.Restart), label = "x")
    val sweep = if (IsDark) Color.White.copy(alpha = 0.07f) else Color.White.copy(alpha = 0.65f)
    drawWithContent {
        drawContent()
        drawRect(Brush.linearGradient(listOf(Color.Transparent, sweep, Color.Transparent), Offset(x, 0f), Offset(x + 300f, 120f)))
    }
}

/** Card that dips to 97% under the finger and gives a light tick, then runs [onClick]. */
fun Modifier.pressable(onClick: () -> Unit): Modifier = composed {
    val src = remember { MutableInteractionSource() }
    val down by src.collectIsPressedAsState()
    val s by androidx.compose.animation.core.animateFloatAsState(if (down) 0.97f else 1f, tween(90), label = "press")
    val haptic = LocalHapticFeedback.current
    scale(s).clickable(src, null) { haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove); onClick() }
}

/** Heart toggle: an outline when not saved; the Lottie heart plays once when it becomes saved. */
@Composable
fun HeartIcon(saved: Boolean, modifier: Modifier = Modifier) {
    if (!saved) {
        androidx.compose.material3.Icon(androidx.compose.material.icons.Icons.Outlined.FavoriteBorder, "Save", tint = Mute, modifier = modifier)
        return
    }
    val comp by com.airbnb.lottie.compose.rememberLottieComposition(com.airbnb.lottie.compose.LottieCompositionSpec.RawRes(com.onroad.app.R.raw.lottie_heart))
    com.airbnb.lottie.compose.LottieAnimation(comp, modifier = modifier, iterations = 1)
}

/** Looping Lottie from res/raw, e.g. the empty-box animation on the Saved page. */
@Composable
fun LoopingLottie(rawRes: Int, modifier: Modifier = Modifier) {
    val comp by com.airbnb.lottie.compose.rememberLottieComposition(com.airbnb.lottie.compose.LottieCompositionSpec.RawRes(rawRes))
    com.airbnb.lottie.compose.LottieAnimation(comp, modifier = modifier, iterations = com.airbnb.lottie.compose.LottieConstants.IterateForever)
}

/** Plays a Lottie from res/raw one time (success tick, bell). */
@Composable
fun OnceLottie(rawRes: Int, modifier: Modifier = Modifier) {
    val comp by com.airbnb.lottie.compose.rememberLottieComposition(com.airbnb.lottie.compose.LottieCompositionSpec.RawRes(rawRes))
    com.airbnb.lottie.compose.LottieAnimation(comp, modifier = modifier, iterations = 1)
}
