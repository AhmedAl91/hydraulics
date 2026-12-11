import math                                  # for basic mathematic operations
from conduit import Conduit
from constants import G, NU
from data_classes import HydraulicState, HydraulicResult, DownstreamBoundary

class Channel(Conduit):
    def __init__(self, **kwargs):

        super().__init__(**kwargs)

    # Rectangular channel geometry

    def width(self, x=0.0):

        fraction = x / self.length

        return self.downstream_width + fraction * (self.upstream_width - self.downstream_width)

    def area(self, depth, x=0.0):

        width = self.width(x)

        return width * depth

    def top_width(self, depth, x=0.0):

        return self.width(x)            # To ensure consistent interface with Pipes

    def wetted_perimeter(self, depth, x=0.0):
        # P = (2 * y) + b
        width = self.width(x)

        return (2 * depth) + width

    def critical_depth(self, flow, x=0.0):
        # yc = (((Q / W) ** 2) / G) ** (1/3)
        width = self.width(x)

        return (((flow / width) ** 2) / G) ** (1/3) 
    
    def max_depth_passed(self, flow, depth, x, energy_grade):

        print("Over-topped channel event.") 

        return {
            "status": "overtopping_event",
            "flow": flow,
            "position": x,
            "depth": depth,
            "energy_grade": energy_grade
        }

    def solve_upstream(self, downstream_state):
        # NOTE this needs to be superseded by the standard step solver method
        
        # Fetch the downstream state
        flow = downstream_state.flow
        downstream_specific_energy = downstream_state.energy_grade - self.downstream_invert

        if self.downstream_width == self.upstream_width:
            # Δy is set → solve Δx
            regime, depth, energy_grade, hydraulic_grade, velocity, head_loss = self.direct_step(flow, downstream_specific_energy)
        else:
            # Δx known → geometry known → solve y_up
            regime, depth, energy_grade, hydraulic_grade, velocity, head_loss = self.dy_dx_integration(flow, downstream_specific_energy)
            # Trial out standard step method and replace this ^

        hydraulic_result = HydraulicResult(
            upstream_state=HydraulicState(
                regime=regime,
                flow=flow,
                depth=depth,
                energy_grade=energy_grade,
                hydraulic_grade=hydraulic_grade,
                velocity=velocity,
            ),
            head_loss=head_loss
        )

        return hydraulic_result
    

    def direct_step(self, flow, available_specific_energy, delta_y=None, critical_tolerance=5e-2, max_iterations=1000000):
        # Direct step method - estimating distance from depth; use standard step as default solver

        # Taking s as accumulated distance upstream:

        #       dy/ds = (Sf - S0) / (1 - Fr**2)
        #       Δs = E_up - E_down / (Sf_mean - S0)

        # The change in depth of free flowing water is proportional to the friction slope (Sf)
        # which is a measure of head loss per unit distance. It is a function of velocity (inferred through Fr)
        # and is eased by the physical slope (S0). This is only valid for subcritical regimes.

        # This method plugs in a small change in depth (Δy) to determine the change in distance (Δs).
        # It only works for straight lengths of channels, i.e. does not work for pipe fittings nor tapered channels 
        # as they have intermittent or variable losses as a function of x (fittings, or change in width).

        # The downstream hydraulic state is defined, the gradient backing upstream is estimated, 
        # and then the upstream hydraulic state is derived. 

        # Interpolation is required afterwards, as small changes in y can result in large x changes, 
        # and can overshoot. 

        # Determine downstream depth from specific energy at boundary
        y = self.depth_from_energy(flow, available_specific_energy, regime="subcritical")

        # Iterative calculation to find water depth for given flow
        s = 0.0
        y_initial = y
        head_loss = 0.0

        if delta_y is None:
            delta_y = max(1e-4, y_initial * 1e-3)

        # ---------------------------------
        # Direct step iteration
        # ---------------------------------

        for _ in range(max_iterations):

            if s >= self.length:
                break

            Fr = self.froude_number(flow, y)

            if abs(1.0 - Fr**2) < critical_tolerance:
                return {
                    "status": "critical_control",
                    "position": self.length - s,
                    "depth": y
                }

            E = self.specific_energy(flow, y)
            Sf = self.manning_friction_slope(flow, y)

            # ---------------------------------
            # Estimate the upstream hydraulic state from the downstream state
            # ---------------------------------

            gradient = (Sf - self.slope) / (1.0 - Fr**2)

            if abs(gradient) < 1e-12:
                # Effectively uniform flow where the depth can be considered constant
                # and therefore can break the loop with a linear estimate.
                remaining = self.length - s
                head_loss += Sf * remaining
                s = self.length
                break

            dy = delta_y if gradient > 0 else -delta_y

            # ---------------------------------
            # Propose a candidate value for depth y at position s, estimate the hydraulic state
            # moving upstream and and validate it with some checks. The loop can be broken
            # early if the depth is considered constant e.g. nearly uniform flow
            # ---------------------------------

            y_candidate = y + dy

            if y_candidate <= 0:
                return {
                    "status": "invalid_depth",
                    "position": self.length - s,
                    "depth": y
                }

            if y_candidate >= self.max_depth:
                return self.max_depth_passed(flow=flow, depth=y_candidate, x=self.length - s, 
                    energy_grade=self.z_value(self.length - s) + self.specific_energy(flow, y))

            Fr_candidate = self.froude_number(flow, y_candidate)

            if abs(1.0 - Fr_candidate**2) < critical_tolerance:
                return {
                    "status": "critical_control",
                    "position": self.length - s,
                    "depth": y
                }

            E_candidate = self.specific_energy(flow, y_candidate)

            Sf_candidate = self.manning_friction_slope(flow, y_candidate)

            Sf_mean = 0.5 * (Sf + Sf_candidate)
            slope_delta = Sf_mean - self.slope

            if abs(slope_delta) < 1e-12:
                # Effectively uniform flow where the depth can be considered constant
                # and therefore can break the loop with a linear estimate.
                remaining = self.length - s
                head_loss += Sf * remaining
                s = self.length
                break

            ds = (E_candidate - E) / slope_delta

            if ds <= 0:
                return {
                    "status": "invalid_step",
                    "position": self.length - s,
                    "depth": y
                } 

            remaining = self.length - s

            if ds > remaining:
                # As ds could be very large: Interpolate to ensure we do not exceed the channel length
                fraction = remaining / ds
                y_candidate = y + fraction * (y_candidate - y)
                ds = remaining

                E_candidate = self.specific_energy(flow, y_candidate)
                Sf_candidate = self.manning_friction_slope(flow, y_candidate)
                Sf_mean = 0.5 * (Sf + Sf_candidate)

            head_loss += Sf_mean * ds
            s += ds
            y = y_candidate

        else: 
            # The loop did not converge
            return {
                "status": "iteration_limit",
                "position": self.length - s,
                "depth": y,
            }
        
        x = self.length - s
        z = self.z_value(x)
        E = self.specific_energy(flow, y)
        H = z + E
        Fr = self.froude_number(flow, y)

        return {
            "status": "complete",
            "regime": "subcritical",
            "position": x,
            "depth": y,
            "energy_grade": H,
            "hydraulic_grade": z + y,
            "specific_energy": E,
            "velocity": self.velocity(flow, y),
            "froude": Fr,
            "head_loss": head_loss,
        }