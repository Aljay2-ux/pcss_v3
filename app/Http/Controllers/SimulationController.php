<?php

namespace App\Http\Controllers;

use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Validation\Rule;

class SimulationController extends Controller
{
    public function update(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'mode' => ['required', Rule::in(['clear', 'pedestrian'])],
        ]);

        $request->session()->put('simulation_mode', $validated['mode']);

        return back();
    }

    public function reset(Request $request): RedirectResponse
    {
        $request->session()->forget('simulation_mode');

        return back();
    }
}
